import hashlib
import hmac
import json
import logging
import math
import os
import random
import re
import secrets
import sys
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from functools import wraps
from getpass import getpass
from logging.handlers import RotatingFileHandler
from pathlib import Path
from threading import Lock

import psycopg
from dotenv import load_dotenv
from flask import (
    Flask,
    has_request_context,
    jsonify,
    render_template,
    request,
    send_from_directory,
    session,
)
from psycopg.rows import dict_row
from werkzeug.middleware.proxy_fix import ProxyFix


ROOT = Path(__file__).resolve().parent
load_dotenv(ROOT / ".env")
DATABASE_URL = os.environ.get("DATABASE_URL", "")
SIEM_LOG_FILE = Path(os.environ.get("SIEM_LOG_FILE", ROOT / "logs" / "siem.jsonl"))
ASSETS = ("eth", "sol", "ada", "xrp", "dot", "avax", "link", "matic", "near", "rndr")
ASSET_PRICES = {
    "ETH": ("Ethereum", 3540.20),
    "SOL": ("Solana", 182.50),
    "ADA": ("Cardano", 0.65),
    "XRP": ("Ripple", 0.59),
    "DOT": ("Polkadot", 8.45),
    "AVAX": ("Avalanche", 38.90),
    "LINK": ("Chainlink", 17.20),
    "MATIC": ("Polygon", 0.74),
    "NEAR": ("NEAR Protocol", 6.80),
    "RNDR": ("Render", 9.15),
}
FIAT_USDT_RATES = {
    "USDT": Decimal("1"),
    "USD": Decimal("1"),
    "EUR": Decimal("1.08"),
}
FIAT_BALANCE_COLUMNS = {
    "USDT": "balance_usdt",
    "EUR": "balance_eur",
    "USD": "balance_usd",
}
CURRENCY_CENT = Decimal("0.01")
PASSWORD_ITERATIONS = 600_000
LEGACY_PASSWORD_ITERATIONS = 260_000
MIN_TRADE_AMOUNT = 1e-8
TRADE_FEE_RATE = 0.001
MAX_PRICE_IMPACT = 0.001
MAX_DEMO_BALANCE_USDT = 1_000_000
MUTATION_LIMIT = 60
MUTATION_WINDOW_SECONDS = 60
COMMON_PASSWORDS = frozenset(
    {
        "password1234",
        "motdepasse123",
        "123456789012",
        "azertyuiop12",
        "qwertyuiop12",
        "changeme1234",
        "administrator",
        "letmein123456",
    }
)
SESSION_TTL = 60 * 60
MARKET_TICK_INTERVAL_SECONDS = 5
MARKET_HISTORY_WINDOW = 60
DEMO_ACCOUNTS_MIGRATION = "remove-known-demo-credentials-v1"
APP_ENV = os.environ.get("APP_ENV", "production").lower()


class JsonLineFormatter(logging.Formatter):
    def format(self, record):
        return json.dumps(
            {
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "event": getattr(record, "event", record.levelname),
                "details": getattr(record, "details", record.getMessage()),
                "user_id": getattr(record, "user_id", None),
                "source_ip": getattr(record, "source_ip", None),
            },
            ensure_ascii=False,
        )


def configure_siem_logger():
    SIEM_LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger("apex.siem")
    logger.setLevel(logging.INFO)
    logger.propagate = False
    if not any(
        isinstance(handler, logging.FileHandler)
        and Path(handler.baseFilename) == SIEM_LOG_FILE.resolve()
        for handler in logger.handlers
    ):
        handler = RotatingFileHandler(
            SIEM_LOG_FILE, maxBytes=10_000_000, backupCount=10, encoding="utf-8"
        )
        handler.setFormatter(JsonLineFormatter())
        logger.addHandler(handler)
    return logger


SIEM_LOGGER = configure_siem_logger()


def log_siem_event(event, details, user_id=None):
    SIEM_LOGGER.info(
        event,
        extra={
            "event": event,
            "details": str(details)[:2000],
            "user_id": user_id,
            "source_ip": request.remote_addr if has_request_context() else None,
        },
    )


def hash_password(password):
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), salt, PASSWORD_ITERATIONS
    )
    return f"{PASSWORD_ITERATIONS}${salt.hex()}${digest.hex()}"


def parse_password_hash(stored_hash):
    parts = stored_hash.split("$")
    if len(parts) == 2:  # ancien format sans compteur d'itérations
        iterations, salt_hex, digest_hex = LEGACY_PASSWORD_ITERATIONS, *parts
    elif len(parts) == 3:
        iterations, salt_hex, digest_hex = int(parts[0]), parts[1], parts[2]
    else:
        raise ValueError("format de hash inconnu")
    if not 1 <= iterations <= 10_000_000:
        raise ValueError("nombre d'itérations invalide")
    return iterations, bytes.fromhex(salt_hex), bytes.fromhex(digest_hex)


def verify_password(password, stored_hash):
    try:
        iterations, salt, expected = parse_password_hash(stored_hash)
    except (AttributeError, ValueError):
        return False
    actual = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
    return hmac.compare_digest(actual, expected)


def password_needs_rehash(stored_hash):
    try:
        return parse_password_hash(stored_hash)[0] < PASSWORD_ITERATIONS
    except (AttributeError, ValueError):
        return False


def validate_new_password(password, username="", minimum=12):
    if not isinstance(password, str) or not minimum <= len(password) <= 256:
        raise ValueError(f"Le mot de passe doit contenir entre {minimum} et 256 caractères.")
    lowered = password.lower()
    if (
        lowered in COMMON_PASSWORDS
        or len(set(password)) < 4
        or (len(username) >= 3 and username.lower() in lowered)
    ):
        raise ValueError("Mot de passe trop prévisible : choisis une phrase de passe plus originale.")


DUMMY_PASSWORD_HASH = hash_password("invalid-demo-login")

app = Flask(__name__, template_folder=str(ROOT), static_folder=None)
TRUSTED_PROXY_COUNT = int(os.environ.get("TRUSTED_PROXY_COUNT", "0") or 0)
if TRUSTED_PROXY_COUNT > 0:
    # Derrière un reverse proxy de confiance (nginx, etc.) : récupère la vraie IP
    # cliente et le schéma HTTPS depuis X-Forwarded-*. Ne jamais activer sans proxy.
    app.wsgi_app = ProxyFix(
        app.wsgi_app,
        x_for=TRUSTED_PROXY_COUNT,
        x_proto=TRUSTED_PROXY_COUNT,
        x_host=TRUSTED_PROXY_COUNT,
    )
app.secret_key = os.environ.get("FLASK_SECRET_KEY")
app.permanent_session_lifetime = timedelta(seconds=SESSION_TTL)
cookie_secure = (
    os.environ.get("COOKIE_SECURE", "0") == "1"
    if APP_ENV == "development"
    else True
)
app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Strict",
    SESSION_COOKIE_SECURE=cookie_secure,
    MAX_CONTENT_LENGTH=2_000_000,
)


def connect():
    if not DATABASE_URL:
        raise RuntimeError("La variable DATABASE_URL doit pointer vers PostgreSQL.")
    return psycopg.connect(DATABASE_URL, row_factory=dict_row)


def initialize_database():
    with connect() as connection:
        statements = (
            """
            CREATE TABLE IF NOT EXISTS users (
                id BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
                username VARCHAR(32) NOT NULL,
                email VARCHAR(254) NOT NULL,
                role VARCHAR(16) NOT NULL DEFAULT 'TRADER'
                    CHECK (role IN ('TRADER', 'SUPERADMIN')),
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                password_hash TEXT NOT NULL,
                auth_version INTEGER NOT NULL DEFAULT 1 CHECK (auth_version > 0)
            )
            """,
            """
            ALTER TABLE users
                ADD COLUMN IF NOT EXISTS auth_version INTEGER NOT NULL DEFAULT 1
                    CHECK (auth_version > 0)
            """,
            """
            CREATE UNIQUE INDEX IF NOT EXISTS users_username_lower_uq
                ON users (LOWER(username));
            """,
            """
            CREATE UNIQUE INDEX IF NOT EXISTS users_email_lower_uq
                ON users (LOWER(email));
            """,
            """
            CREATE TABLE IF NOT EXISTS wallets (
                id BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
                user_id BIGINT NOT NULL UNIQUE REFERENCES users(id) ON DELETE CASCADE,
                balance_usdt DOUBLE PRECISION NOT NULL DEFAULT 10000
                    CHECK (balance_usdt >= 0),
                balance_eur DOUBLE PRECISION NOT NULL DEFAULT 0
                    CHECK (balance_eur >= 0),
                balance_usd DOUBLE PRECISION NOT NULL DEFAULT 0
                    CHECK (balance_usd >= 0),
                assets_json TEXT NOT NULL DEFAULT '{}',
                pub_key TEXT NOT NULL
            );
            """,
            """
            ALTER TABLE wallets
                ADD COLUMN IF NOT EXISTS balance_eur DOUBLE PRECISION NOT NULL DEFAULT 0
                    CHECK (balance_eur >= 0)
            """,
            """
            ALTER TABLE wallets
                ADD COLUMN IF NOT EXISTS balance_usd DOUBLE PRECISION NOT NULL DEFAULT 0
                    CHECK (balance_usd >= 0)
            """,
            """
            CREATE TABLE IF NOT EXISTS cryptos (
                id BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
                symbol VARCHAR(12) NOT NULL UNIQUE,
                name VARCHAR(80) NOT NULL,
                current_price DOUBLE PRECISION NOT NULL CHECK (current_price > 0)
            );
            """,
            """
            CREATE TABLE IF NOT EXISTS market_price_history (
                id BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
                symbol VARCHAR(12) NOT NULL REFERENCES cryptos(symbol) ON DELETE CASCADE,
                price DOUBLE PRECISION NOT NULL CHECK (price > 0),
                recorded_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
            """,
            """
            CREATE INDEX IF NOT EXISTS market_price_history_symbol_time_idx
                ON market_price_history (symbol, recorded_at DESC, id DESC)
            """,
            """
            CREATE TABLE IF NOT EXISTS market_state (
                id SMALLINT PRIMARY KEY CHECK (id = 1),
                last_tick_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                last_pruned_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS transactions (
                id BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
                user_id BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                pair VARCHAR(32) NOT NULL,
                side VARCHAR(4) NOT NULL CHECK (side IN ('BUY', 'SELL')),
                amount DOUBLE PRECISION NOT NULL CHECK (amount >= 0),
                price DOUBLE PRECISION NOT NULL CHECK (price >= 0),
                total DOUBLE PRECISION NOT NULL CHECK (total >= 0),
                note VARCHAR(500) NOT NULL DEFAULT '',
                timestamp TIMESTAMPTZ NOT NULL DEFAULT NOW()
            );
            """,
            """
            CREATE INDEX IF NOT EXISTS transactions_pair_time_idx
                ON transactions (pair, timestamp DESC)
            """,
            """
            CREATE TABLE IF NOT EXISTS audit_logs (
                id BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
                timestamp TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                event VARCHAR(100) NOT NULL,
                details VARCHAR(2000) NOT NULL
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS app_migrations (
                version VARCHAR(100) PRIMARY KEY,
                applied_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS auth_attempts (
                id BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
                action VARCHAR(16) NOT NULL,
                source_ip VARCHAR(64) NOT NULL,
                identity_key CHAR(64) NOT NULL,
                succeeded BOOLEAN NOT NULL,
                attempted_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
            """,
            """
            CREATE INDEX IF NOT EXISTS auth_attempts_ip_time_idx
                ON auth_attempts (action, source_ip, attempted_at DESC)
            """,
            """
            CREATE INDEX IF NOT EXISTS auth_attempts_identity_time_idx
                ON auth_attempts (action, identity_key, attempted_at DESC)
            """,
            """
            CREATE INDEX IF NOT EXISTS auth_attempts_time_idx
                ON auth_attempts (attempted_at)
            """,
        )
        for statement in statements:
            connection.execute(statement)
        connection.execute(
            "DELETE FROM auth_attempts WHERE attempted_at < NOW() - INTERVAL '30 days'"
        )
        if connection.execute("SELECT COUNT(*) AS count FROM cryptos").fetchone()["count"] == 0:
            seed_database(connection)
        for symbol, (name, price) in ASSET_PRICES.items():
            connection.execute(
                """
                INSERT INTO cryptos (symbol, name, current_price)
                VALUES (%s, %s, %s)
                ON CONFLICT (symbol) DO UPDATE
                SET name = EXCLUDED.name
                """,
                (symbol, name, price),
            )
        connection.execute(
            """
            INSERT INTO market_state (id)
            VALUES (1)
            ON CONFLICT (id) DO NOTHING
            """
        )
        connection.execute(
            """
            INSERT INTO market_price_history (symbol, price)
            SELECT symbol, current_price
            FROM cryptos AS crypto
            WHERE NOT EXISTS (
                SELECT 1
                FROM market_price_history AS history
                WHERE history.symbol = crypto.symbol
            )
            """
        )
        migrate_demo_accounts(connection)


def seed_database(connection):
    for symbol, (name, price) in ASSET_PRICES.items():
        connection.execute(
            """
            INSERT INTO cryptos (symbol, name, current_price)
            VALUES (%s, %s, %s)
            ON CONFLICT (symbol) DO UPDATE SET name = EXCLUDED.name
            """,
            (symbol, name, price),
        )
    connection.execute(
        "INSERT INTO audit_logs (event, details) VALUES (%s, %s)",
        ("SYSTEM_BOOT", "ApexPro FinTech Exchange initialisé."),
    )


def migrate_demo_accounts(connection):
    migration = connection.execute(
        "SELECT version FROM app_migrations WHERE version = %s",
        (DEMO_ACCOUNTS_MIGRATION,),
    ).fetchone()
    if migration:
        return

    demo_accounts = (
        ("user1", "user1@apexpro.io"),
        ("alice", "alice@apexpro.io"),
        ("admin", "admin@apexpro.io"),
    )
    revoked_accounts = 0
    for username, email in demo_accounts:
        result = connection.execute(
            """
            UPDATE users
            SET password_hash = %s,
                role = CASE WHEN role = 'SUPERADMIN' THEN 'TRADER' ELSE role END,
                auth_version = auth_version + 1
            WHERE LOWER(username) = %s AND LOWER(email) = %s
            """,
            (hash_password(secrets.token_urlsafe(32)), username, email),
        )
        revoked_accounts += result.rowcount
    connection.execute(
        "INSERT INTO app_migrations (version) VALUES (%s)",
        (DEMO_ACCOUNTS_MIGRATION,),
    )
    if revoked_accounts:
        log_siem_event(
            "DEMO_CREDENTIALS_REVOKED",
            "Mots de passe de démonstration révoqués; rôle admin de démonstration retiré.",
        )

def create_admin(username, email, password):
    username = username.strip()
    email = email.strip().lower()
    if not re.fullmatch(r"[A-Za-z0-9_]{3,32}", username):
        raise ValueError("Le pseudo doit contenir 3 à 32 lettres, chiffres ou tirets bas.")
    if len(email) > 254 or not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
        raise ValueError("Adresse e-mail invalide.")
    if len(password) < 16 or len(password) > 256:
        raise ValueError("Le mot de passe administrateur doit contenir 16 à 256 caractères.")

    with connect() as connection:
        matching_users = connection.execute(
            """
            SELECT id, username, email FROM users
            WHERE LOWER(username) = LOWER(%s) OR LOWER(email) = LOWER(%s)
            FOR UPDATE
            """,
            (username, email),
        ).fetchall()
        if matching_users:
            if (
                len(matching_users) != 1
                or matching_users[0]["username"].lower() != username.lower()
                or matching_users[0]["email"].lower() != email.lower()
            ):
                raise ValueError("Le pseudo ou l'adresse e-mail appartient déjà à un autre compte.")
            admin_id = matching_users[0]["id"]
            connection.execute(
                """
                UPDATE users
                SET role = 'SUPERADMIN',
                    password_hash = %s,
                    auth_version = auth_version + 1
                WHERE id = %s
                """,
                (hash_password(password), admin_id),
            )
        else:
            admin = connection.execute(
                """
                INSERT INTO users (username, email, role, password_hash)
                VALUES (%s, %s, 'SUPERADMIN', %s) RETURNING id
                """,
                (username, email, hash_password(password)),
            ).fetchone()
            admin_id = admin["id"]
        connection.execute(
            """
            INSERT INTO wallets (user_id, balance_usdt, assets_json, pub_key)
            VALUES (%s, 0, %s, %s)
            ON CONFLICT (user_id) DO NOTHING
            """,
            (admin_id, json.dumps({asset: 0 for asset in ASSETS}),
             f"SIM-DEMO-{secrets.token_hex(12)}"),
        )
        connection.execute(
            "INSERT INTO audit_logs (event, details) VALUES (%s, %s)",
            ("ADMIN_PROVISIONED", f"Administrateur créé ou réinitialisé : {username}"),
        )
    log_siem_event("ADMIN_PROVISIONED", f"Administrateur créé ou réinitialisé : {username}")


def create_admin_interactive():
    print("Création d'un compte administrateur.")
    username = input("Pseudo admin : ")
    email = input("Adresse e-mail admin : ")
    password = getpass("Mot de passe admin (16 caractères minimum) : ")
    confirmation = getpass("Confirme le mot de passe : ")
    if not hmac.compare_digest(password, confirmation):
        raise ValueError("Les mots de passe ne correspondent pas.")
    create_admin(username, email, password)
    print(f"Compte administrateur prêt : {username}")


def username_key(value):
    return hashlib.sha256(value.strip().lower().encode("utf-8")).hexdigest()


def auth_rate_limit(
    connection, action, identity, max_identity, max_ip, window_minutes, max_identity_global=None
):
    """Limite par couple (identifiant, IP) pour qu'un tiers ne puisse pas verrouiller
    le compte d'une victime, par IP, et par identifiant toutes IP confondues avec un
    seuil bien plus haut (force brute distribuée)."""
    source_ip = request.remote_addr or "unknown"
    result = connection.execute(
        """
        SELECT
            COUNT(*) FILTER (
                WHERE identity_key = %s AND source_ip = %s
                  AND (%s = 'register' OR succeeded = FALSE)
            ) AS identity_failures,
            COUNT(*) FILTER (
                WHERE source_ip = %s AND (%s = 'register' OR succeeded = FALSE)
            ) AS ip_failures,
            COUNT(*) FILTER (
                WHERE identity_key = %s AND (%s = 'register' OR succeeded = FALSE)
            ) AS identity_global_failures
        FROM auth_attempts
        WHERE action = %s
          AND attempted_at > NOW() - (%s * INTERVAL '1 minute')
        """,
        (
            username_key(identity),
            source_ip,
            action,
            source_ip,
            action,
            username_key(identity),
            action,
            action,
            window_minutes,
        ),
    ).fetchone()
    if max_identity_global is None:
        max_identity_global = max_identity * 10
    return (
        result["identity_failures"] >= max_identity
        or result["ip_failures"] >= max_ip
        or result.get("identity_global_failures", 0) >= max_identity_global
    )


def record_auth_attempt(connection, action, identity, succeeded):
    connection.execute(
        """
        INSERT INTO auth_attempts (action, source_ip, identity_key, succeeded)
        VALUES (%s, %s, %s, %s)
        """,
        (
            action,
            request.remote_addr or "unknown",
            username_key(identity),
            succeeded,
        ),
    )


def get_user(user_id=None):
    user_id = user_id or session.get("user_id")
    if not user_id:
        return None
    with connect() as connection:
        user = connection.execute(
            "SELECT id, username, email, role, created_at, auth_version FROM users WHERE id = %s",
            (user_id,),
        ).fetchone()
    if user:
        user = dict(user)
        auth_version = user.pop("auth_version")
        if user_id == session.get("user_id") and session.get("auth_version") != auth_version:
            session.clear()
            log_siem_event("SESSION_REVOKED", "Session invalide ou révoquée.", user_id)
            return None
        user["created_at"] = str(user["created_at"])
    elif user_id == session.get("user_id"):
        session.clear()
    return user


def require_user():
    user = get_user()
    if user is None:
        log_siem_event("ACCESS_DENIED", f"Accès non authentifié à {request.path}")
        return None, (jsonify(error="Authentification requise."), 401)
    return user, None


def require_csrf():
    expected = session.get("csrf_token", "")
    supplied = request.headers.get("X-CSRF-Token", "")
    if not expected or not hmac.compare_digest(supplied, expected):
        user_id = session.get("user_id")
        log_siem_event("ACCESS_DENIED", "Jeton anti-CSRF manquant ou invalide.", user_id)
        record_audit("CSRF_REJECTED", "Jeton anti-CSRF manquant ou invalide.")
        return jsonify(error="Jeton de sécurité manquant ou invalide."), 403
    return None


def record_audit(event, details):
    try:
        with connect() as connection:
            connection.execute(
                "INSERT INTO audit_logs (event, details) VALUES (%s, %s)",
                (str(event)[:100], str(details)[:2000]),
            )
    except psycopg.Error:
        app.logger.exception("Échec d’écriture d’un événement dans audit_logs")


_mutation_hits = {}
_mutation_lock = Lock()


def mutation_rate_limited(user_id):
    """Limite en mémoire (par processus) des requêtes authentifiées modifiant l'état."""
    now = datetime.now(timezone.utc).timestamp()
    with _mutation_lock:
        hits = [t for t in _mutation_hits.get(user_id, []) if now - t < MUTATION_WINDOW_SECONDS]
        limited = len(hits) >= MUTATION_LIMIT
        if not limited:
            hits.append(now)
        _mutation_hits[user_id] = hits
        if len(_mutation_hits) > 10_000:
            for key in [k for k, v in _mutation_hits.items() if not v or now - v[-1] > MUTATION_WINDOW_SECONDS]:
                _mutation_hits.pop(key, None)
    return limited


def api_mutation(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        user, error = require_user()
        if error:
            return error
        csrf_error = require_csrf()
        if csrf_error:
            return csrf_error
        if mutation_rate_limited(user["id"]):
            log_siem_event("RATE_LIMITED", f"Trop de requêtes sur {request.path}", user["id"])
            return jsonify(error="Trop de requêtes. Réessaie dans une minute."), 429
        return view(user, *args, **kwargs)

    return wrapped


def read_json():
    payload = request.get_json(silent=False)
    if not isinstance(payload, dict):
        raise ValueError("Le corps doit être un objet JSON.")
    return payload


def read_state(connection, current_user):
    is_admin = current_user["role"] == "SUPERADMIN"
    if is_admin:
        users = connection.execute(
            "SELECT id, username, email, role, created_at FROM users ORDER BY id"
        ).fetchall()
        wallet_rows = connection.execute("SELECT * FROM wallets ORDER BY id").fetchall()
        transaction_rows = connection.execute(
            "SELECT * FROM transactions ORDER BY id DESC"
        ).fetchall()
        audit_rows = connection.execute(
            "SELECT * FROM audit_logs ORDER BY id DESC LIMIT 500"
        ).fetchall()
    else:
        users = connection.execute(
            """SELECT id, username, email, role, created_at FROM users
               WHERE id = %s""",
            (current_user["id"],),
        ).fetchall()
        wallet_rows = connection.execute(
            "SELECT * FROM wallets WHERE user_id = %s", (current_user["id"],)
        ).fetchall()
        transaction_rows = connection.execute(
            "SELECT * FROM transactions WHERE user_id = %s ORDER BY id DESC",
            (current_user["id"],),
        ).fetchall()
        audit_rows = []

    normalized_users = []
    for row in users:
        item = dict(row)
        item["created_at"] = str(item["created_at"])
        normalized_users.append(item)

    wallets = []
    for row in wallet_rows:
        wallet = dict(row)
        assets = json.loads(wallet.pop("assets_json"))
        wallets.append({**wallet, **assets})

    transactions = []
    for row in transaction_rows:
        transaction = dict(row)
        transaction["timestamp"] = str(transaction["timestamp"])
        transactions.append(transaction)

    logs = []
    for row in audit_rows:
        item = dict(row)
        item["timestamp"] = str(item["timestamp"])
        logs.append(item)

    return {
        "users": normalized_users,
        "wallets": wallets,
        "transactions": transactions,
        "audit_logs": logs,
    }


def read_market(connection):
    crypto_rows = connection.execute(
        "SELECT symbol, name, current_price FROM cryptos ORDER BY symbol"
    ).fetchall()
    history_rows = connection.execute(
        """
        SELECT crypto.symbol, history.price, history.recorded_at
        FROM cryptos AS crypto
        CROSS JOIN LATERAL (
            SELECT price, recorded_at, id
            FROM market_price_history
            WHERE symbol = crypto.symbol
            ORDER BY recorded_at DESC, id DESC
            LIMIT %s
        ) AS history
        ORDER BY crypto.symbol, history.recorded_at
        """,
        (MARKET_HISTORY_WINDOW,),
    ).fetchall()
    daily_rows = connection.execute(
        """
        SELECT symbol, MIN(price) AS low_price, MAX(price) AS high_price
        FROM market_price_history
        WHERE recorded_at >= NOW() - INTERVAL '24 hours'
        GROUP BY symbol
        """
    ).fetchall()
    opening_rows = connection.execute(
        """
        SELECT DISTINCT ON (symbol) symbol, price
        FROM market_price_history
        WHERE recorded_at >= NOW() - INTERVAL '24 hours'
        ORDER BY symbol, recorded_at, id
        """
    ).fetchall()
    volume_rows = connection.execute(
        """
        SELECT pair, COALESCE(SUM(total), 0) AS volume
        FROM transactions
        WHERE timestamp >= NOW() - INTERVAL '24 hours'
        GROUP BY pair
        """
    ).fetchall()
    recent_trade_rows = connection.execute(
        """
        SELECT pair, side, amount, price, timestamp
        FROM transactions
        ORDER BY id DESC
        LIMIT 20
        """
    ).fetchall()

    histories = {}
    for row in history_rows:
        histories.setdefault(row["symbol"], []).append(
            {
                "time": row["recorded_at"].strftime("%H:%M:%S"),
                "price": row["price"],
            }
        )
    daily_stats = {row["symbol"]: row for row in daily_rows}
    opening_prices = {row["symbol"]: row["price"] for row in opening_rows}
    volumes = {row["pair"]: row["volume"] for row in volume_rows}

    assets = []
    for row in crypto_rows:
        symbol = row["symbol"]
        price = row["current_price"]
        stats = daily_stats.get(symbol, {})
        opening_price = opening_prices.get(symbol, price)
        change = ((price - opening_price) / opening_price * 100) if opening_price else 0
        assets.append(
            {
                "symbol": symbol,
                "name": row["name"],
                "price": price,
                "change24h": change,
                "high24h": stats.get("high_price", price),
                "low24h": stats.get("low_price", price),
                "volume24h": volumes.get(f"{symbol}/USDT", 0),
                "history": histories.get(symbol, []),
            }
        )

    recent_trades = []
    for row in recent_trade_rows:
        recent_trades.append(
            {
                "pair": row["pair"],
                "side": row["side"],
                "amount": row["amount"],
                "price": row["price"],
                "timestamp": row["timestamp"].strftime("%H:%M:%S"),
            }
        )
    return {"assets": assets, "recent_trades": recent_trades}


def advance_market(connection):
    # Lecture sans verrou d'abord : la plupart des polls n'ont rien à écrire.
    peek = connection.execute("SELECT last_tick_at FROM market_state WHERE id = 1").fetchone()
    if (
        peek is not None
        and (datetime.now(timezone.utc) - peek["last_tick_at"]).total_seconds()
        < MARKET_TICK_INTERVAL_SECONDS
    ):
        return False
    market_state = connection.execute(
        "SELECT last_tick_at, last_pruned_at FROM market_state WHERE id = 1 FOR UPDATE"
    ).fetchone()
    if market_state is None:
        raise RuntimeError("L'état du marché n'est pas initialisé.")

    now = datetime.now(timezone.utc)
    if (now - market_state["last_tick_at"]).total_seconds() < MARKET_TICK_INTERVAL_SECONDS:
        return False

    crypto_rows = connection.execute(
        "SELECT symbol, current_price FROM cryptos ORDER BY symbol FOR UPDATE"
    ).fetchall()
    for row in crypto_rows:
        change = random.uniform(-0.0015, 0.0015)
        if random.random() < 0.01:
            change += random.choice((-1, 1)) * random.uniform(0.005, 0.02)
        price = max(0.000001, row["current_price"] * (1 + change))
        connection.execute(
            "UPDATE cryptos SET current_price = %s WHERE symbol = %s",
            (price, row["symbol"]),
        )
        connection.execute(
            "INSERT INTO market_price_history (symbol, price) VALUES (%s, %s)",
            (row["symbol"], price),
        )

    connection.execute(
        "UPDATE market_state SET last_tick_at = %s WHERE id = 1",
        (now,),
    )
    if (now - market_state["last_pruned_at"]).total_seconds() >= 3600:
        connection.execute(
            """
            DELETE FROM market_price_history
            WHERE recorded_at < %s - INTERVAL '24 hours'
            """,
            (now,),
        )
        connection.execute(
            "UPDATE market_state SET last_pruned_at = %s WHERE id = 1",
            (now,),
        )
    return True


def state_with_csrf(connection, user):
    return {
        **read_state(connection, user),
        "market": read_market(connection),
        "fiat_rates": {currency: float(rate) for currency, rate in FIAT_USDT_RATES.items()},
        "csrf_token": session["csrf_token"],
        "current_user": user,
    }


def validate_trade(order):
    pair = str(order.get("pair", "")).upper()
    asset = pair[:-5] if pair.endswith("/USDT") else ""
    side = order.get("side")
    amount = order.get("amount")
    note = re.sub(r"[\x00-\x1f\x7f]", " ", str(order.get("note", "")))[:500]
    if asset.lower() not in ASSETS or side not in ("BUY", "SELL"):
        raise ValueError("Paire ou sens d'ordre invalide.")
    if (
        isinstance(amount, bool)
        or not isinstance(amount, (int, float))
        or not math.isfinite(amount)
        or amount < MIN_TRADE_AMOUNT
        or amount > 1_000_000_000
    ):
        raise ValueError("Montant invalide.")
    return pair, asset.lower(), side, amount, note


def execute_demo_trade(connection, user, order):
    pair, asset, side, amount, note = validate_trade(order)
    advance_market(connection)
    market_row = connection.execute(
        "SELECT current_price FROM cryptos WHERE symbol = %s FOR UPDATE",
        (asset.upper(),),
    ).fetchone()
    if market_row is None:
        raise ValueError("Cours de l'actif introuvable.")
    price = market_row["current_price"]
    total = round(amount * price, 8)
    if not math.isfinite(total):
        raise ValueError("Montant total invalide.")
    fee = round(total * TRADE_FEE_RATE, 8)

    wallet = connection.execute(
        "SELECT * FROM wallets WHERE user_id = %s FOR UPDATE", (user["id"],)
    ).fetchone()
    if wallet is None:
        raise ValueError("Portefeuille introuvable.")

    assets = json.loads(wallet["assets_json"])
    asset_balance = assets.get(asset, 0)
    balance_usdt = wallet["balance_usdt"]
    if side == "BUY":
        if balance_usdt < total + fee:
            raise ValueError("Solde USDT insuffisant.")
        balance_usdt = round(balance_usdt - total - fee, 8)
        assets[asset] = asset_balance + amount
    else:
        if asset_balance < amount:
            raise ValueError(f"Solde {asset.upper()} insuffisant.")
        assets[asset] = asset_balance - amount
        balance_usdt = round(balance_usdt + total - fee, 8)

    connection.execute(
        "UPDATE wallets SET balance_usdt = %s, assets_json = %s WHERE user_id = %s",
        (balance_usdt, json.dumps(assets), user["id"]),
    )
    connection.execute(
        """
        INSERT INTO transactions (user_id, pair, side, amount, price, total, note)
        VALUES (%s, %s, %s, %s, %s, %s, %s)
        """,
        (user["id"], pair, side, amount, price, total, note),
    )
    # Impact plafonné sous les frais aller-retour (2 x 0,1 %) : l'achat/revente en
    # boucle ne peut plus fabriquer de solde.
    impact = min(MAX_PRICE_IMPACT, total / 20_000_000)
    direction = 1 if side == "BUY" else -1
    updated_price = max(0.000001, price * (1 + direction * impact))
    connection.execute(
        "UPDATE cryptos SET current_price = %s WHERE symbol = %s",
        (updated_price, asset.upper()),
    )
    connection.execute(
        "INSERT INTO market_price_history (symbol, price) VALUES (%s, %s)",
        (asset.upper(), updated_price),
    )
    details = f"{side} {amount} {pair} à {price} USDT (frais {fee} USDT)"
    connection.execute(
        "INSERT INTO audit_logs (event, details) VALUES (%s, %s)",
        ("TRADE_EXECUTED", details),
    )
    return details


def execute_demo_deposit(connection, user, amount):
    if isinstance(amount, bool) or amount not in (500, 1000, 5000, 10000):
        raise ValueError("Montant de dépôt de démonstration invalide.")
    cursor = connection.execute(
        """
        UPDATE wallets SET balance_usdt = balance_usdt + %s
        WHERE user_id = %s AND balance_usdt + %s <= %s
        """,
        (amount, user["id"], amount, MAX_DEMO_BALANCE_USDT),
    )
    if cursor.rowcount != 1:
        raise ValueError("Portefeuille introuvable ou plafond de démonstration atteint.")
    details = f"Dépôt fictif de {amount} USDT"
    connection.execute(
        "INSERT INTO audit_logs (event, details) VALUES (%s, %s)",
        ("DEMO_DEPOSIT", details),
    )
    return details


def execute_demo_conversion(connection, user, payload):
    source = str(payload.get("from_currency", "")).upper()
    target = str(payload.get("to_currency", "")).upper()
    if source not in FIAT_USDT_RATES or target not in FIAT_USDT_RATES or source == target:
        raise ValueError("Choisis deux devises différentes parmi USDT, EUR et USD.")

    raw_amount = payload.get("amount")
    if (
        isinstance(raw_amount, bool)
        or not isinstance(raw_amount, (int, float))
        or not math.isfinite(raw_amount)
    ):
        raise ValueError("Montant de conversion invalide.")
    try:
        amount = Decimal(str(raw_amount))
        if (
            amount <= 0
            or amount > Decimal("1000000000")
            or amount.quantize(CURRENCY_CENT) != amount
        ):
            raise ValueError("Le montant doit être positif et limité à deux décimales.")
    except InvalidOperation as error:
        raise ValueError("Montant de conversion invalide.") from error

    wallet = connection.execute(
        """
        SELECT balance_usdt, balance_eur, balance_usd
        FROM wallets
        WHERE user_id = %s
        FOR UPDATE
        """,
        (user["id"],),
    ).fetchone()
    if wallet is None:
        raise ValueError("Portefeuille introuvable.")

    source_balance = Decimal(str(wallet[FIAT_BALANCE_COLUMNS[source]]))
    if amount > source_balance:
        raise ValueError(f"Solde {source} insuffisant.")

    converted_amount = (
        amount * FIAT_USDT_RATES[source] / FIAT_USDT_RATES[target]
    ).quantize(CURRENCY_CENT, rounding=ROUND_HALF_UP)
    balances = {
        currency: Decimal(str(wallet[column]))
        for currency, column in FIAT_BALANCE_COLUMNS.items()
    }
    balances[source] -= amount
    balances[target] += converted_amount
    cursor = connection.execute(
        """
        UPDATE wallets
        SET balance_usdt = %s, balance_eur = %s, balance_usd = %s
        WHERE user_id = %s
        """,
        (
            float(balances["USDT"]),
            float(balances["EUR"]),
            float(balances["USD"]),
            user["id"],
        ),
    )
    if cursor.rowcount != 1:
        raise ValueError("Portefeuille introuvable.")

    rate = FIAT_USDT_RATES[source] / FIAT_USDT_RATES[target]
    details = (
        f"Conversion fictive de {amount:.2f} {source} en "
        f"{converted_amount:.2f} {target} (taux simulé : {rate:.4f})"
    )
    connection.execute(
        "INSERT INTO audit_logs (event, details) VALUES (%s, %s)",
        ("DEMO_CURRENCY_CONVERTED", details),
    )
    return details


def start_user_session(user):
    session.clear()
    session.permanent = True
    session["user_id"] = user["id"]
    session["auth_version"] = user["auth_version"]
    session["csrf_token"] = secrets.token_urlsafe(32)


def login_response(user):
    start_user_session(user)
    public_user = {key: value for key, value in user.items() if key != "auth_version"}
    with connect() as connection:
        state = state_with_csrf(connection, user)
    state["current_user"] = public_user
    return jsonify(user=public_user, state=state)


@app.get("/")
def index():
    return render_template("index.html")


@app.get("/assets/<path:filename>")
def asset(filename):
    if filename not in {"app.js", "styles.css", "tailwind.css"}:
        return "", 404
    return send_from_directory(ROOT, filename)


@app.get("/api/state")
def api_state():
    user, error = require_user()
    if error:
        return error
    with connect() as connection:
        advance_market(connection)
        return jsonify(state_with_csrf(connection, user))


@app.get("/api/market")
def api_market():
    user, error = require_user()
    if error:
        return error
    with connect() as connection:
        advance_market(connection)
        return jsonify(market=read_market(connection))


@app.post("/api/login")
def api_login():
    username = ""
    try:
        login = read_json()
        username = str(login.get("username", "")).strip()[:100]
        password = login.get("password", "")
        if not isinstance(password, str) or len(password) > 256:
            raise ValueError("Identifiants invalides.")
        with connect() as connection:
            if auth_rate_limit(connection, "login", username, 10, 30, 15):
                log_siem_event("LOGIN_RATE_LIMITED", f"Limite de connexion atteinte pour {username!r}")
                return jsonify(error="Trop de tentatives. Réessaie dans quelques minutes."), 429
            row = connection.execute(
                """SELECT id, username, email, role, created_at, password_hash, auth_version
                   FROM users WHERE LOWER(username) = LOWER(%s)""",
                (username,),
            ).fetchone()
            stored_hash = row["password_hash"] if row else DUMMY_PASSWORD_HASH
            valid_password = verify_password(password, stored_hash)
            if row is None or not valid_password:
                record_auth_attempt(connection, "login", username, False)
                log_siem_event("LOGIN_FAILED", f"Échec de connexion pour {username!r}")
                record_audit("LOGIN_FAILED", f"Échec de connexion pour {username!r}")
                return jsonify(error="Identifiant ou mot de passe incorrect."), 401
            record_auth_attempt(connection, "login", username, True)
            if password_needs_rehash(stored_hash):
                connection.execute(
                    "UPDATE users SET password_hash = %s WHERE id = %s",
                    (hash_password(password), row["id"]),
                )
            user = {
                key: row[key]
                for key in ("id", "username", "email", "role", "created_at", "auth_version")
            }
            user["created_at"] = str(user["created_at"])
        log_siem_event("LOGIN_SUCCESS", f"Connexion réussie pour {user['username']}", user["id"])
        record_audit("LOGIN_SUCCESS", f"Connexion réussie pour {user['username']}")
        return login_response(user)
    except (ValueError, TypeError) as error:
        log_siem_event("REQUEST_REJECTED", f"Connexion invalide : {error}")
        return jsonify(error=str(error)), 400
    except psycopg.Error:
        app.logger.exception("Erreur PostgreSQL pendant la connexion")
        log_siem_event("APPLICATION_ERROR", "Erreur PostgreSQL pendant la connexion")
        return jsonify(error="Erreur lors de la connexion à la base de données."), 500


@app.post("/api/register")
def api_register():
    username = "unknown"
    try:
        payload = read_json()
        username = str(payload.get("username", "")).strip()
        email = str(payload.get("email", "")).strip().lower()
        password = payload.get("password", "")
        if not re.fullmatch(r"[A-Za-z0-9_]{3,32}", username):
            raise ValueError("Le pseudo doit contenir 3 à 32 lettres, chiffres ou tirets bas.")
        if len(email) > 254 or not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
            raise ValueError("Adresse e-mail invalide.")
        validate_new_password(password, username)

        with connect() as connection:
            if auth_rate_limit(connection, "register", username, 5, 20, 60):
                log_siem_event("REGISTRATION_RATE_LIMITED", "Limite d'inscriptions atteinte.")
                return jsonify(error="Trop de tentatives d'inscription depuis ce compte ou cette adresse."), 429
            user_row = connection.execute(
                """
                INSERT INTO users (username, email, role, password_hash)
                VALUES (%s, %s, 'TRADER', %s)
                RETURNING id, username, email, role, created_at, auth_version
                """,
                (username, email, hash_password(password)),
            ).fetchone()
            connection.execute(
                """
                INSERT INTO wallets (user_id, balance_usdt, assets_json, pub_key)
                VALUES (%s, 10000, %s, %s)
                """,
                (user_row["id"], json.dumps({asset: 0 for asset in ASSETS}),
                 f"SIM-DEMO-{secrets.token_hex(12)}"),
            )
            user = dict(user_row)
            user["created_at"] = str(user["created_at"])
            record_auth_attempt(connection, "register", username, True)
        log_siem_event("ACCOUNT_REGISTERED", f"Compte créé pour {username}", user["id"])
        record_audit("ACCOUNT_REGISTERED", f"Compte créé pour {username}")
        return login_response(user), 201
    except psycopg.errors.UniqueViolation:
        with connect() as connection:
            record_auth_attempt(
                connection,
                "register",
                username,
                False,
            )
        log_siem_event("REGISTRATION_REJECTED", "Pseudo ou adresse e-mail déjà utilisé.")
        return jsonify(error="Ce pseudo ou cette adresse e-mail est déjà utilisé."), 409
    except (ValueError, TypeError) as error:
        log_siem_event("REGISTRATION_REJECTED", str(error))
        return jsonify(error=str(error)), 400
    except psycopg.Error:
        app.logger.exception("Erreur PostgreSQL pendant l'inscription")
        log_siem_event("APPLICATION_ERROR", "Erreur PostgreSQL pendant l'inscription")
        return jsonify(error="Erreur lors de la création du compte."), 500


@app.post("/api/logout")
@api_mutation
def api_logout(user):
    # Incrémente auth_version : un cookie de session volé ne survit pas à la déconnexion.
    try:
        with connect() as connection:
            connection.execute(
                "UPDATE users SET auth_version = auth_version + 1 WHERE id = %s",
                (user["id"],),
            )
    except psycopg.Error:
        app.logger.exception("Échec de révocation des sessions à la déconnexion")
    log_siem_event("LOGOUT", "Déconnexion et révocation des sessions.", user["id"])
    session.clear()
    response = jsonify(ok=True)
    response.delete_cookie(
        "session",
        path="/",
        httponly=True,
        secure=app.config["SESSION_COOKIE_SECURE"],
        samesite="Strict",
    )
    return response


@app.post("/api/audit")
@api_mutation
def api_audit(user):
    if user["role"] != "SUPERADMIN":
        log_siem_event(
            "ACCESS_DENIED",
            "Tentative d'accès au journal d'audit réservée à l'administration.",
            user["id"],
        )
        return jsonify(error="Accès réservé à l’administration."), 403
    try:
        event_data = read_json()
        raw_event = str(event_data.get("event", ""))
        if not re.fullmatch(r"[A-Z0-9_]{1,60}", raw_event):
            raise ValueError("Nom d'événement invalide.")
        # Préfixe imposé : l'interface ne peut pas imiter les événements du serveur
        # (LOGIN_SUCCESS, DB_RESET, ...).
        event = f"UI_{raw_event}"
        details = re.sub(r"[\x00-\x1f\x7f]", " ", str(event_data.get("details", "")))[:500]
        with connect() as connection:
            row = connection.execute(
                """
                INSERT INTO audit_logs (event, details)
                VALUES (%s, %s) RETURNING id, timestamp, event, details
                """,
                (event, details),
            ).fetchone()
        log_siem_event(event, details, user["id"])
        result = dict(row)
        result["timestamp"] = str(result["timestamp"])
        return jsonify(result), 201
    except (ValueError, TypeError) as error:
        log_siem_event("REQUEST_REJECTED", f"Événement d'audit invalide : {error}", user["id"])
        return jsonify(error=str(error)), 400


@app.post("/api/trade")
@api_mutation
def api_trade(user):
    try:
        order = read_json()
        with connect() as connection:
            details = execute_demo_trade(connection, user, order)
            state = state_with_csrf(connection, user)
        log_siem_event("TRADE_EXECUTED", details, user["id"])
        return jsonify(state)
    except (ValueError, TypeError) as error:
        log_siem_event("TRADE_REJECTED", str(error), user["id"])
        record_audit("TRADE_REJECTED", str(error))
        return jsonify(error=str(error)), 400
    except psycopg.Error:
        app.logger.exception("Erreur PostgreSQL pendant une transaction")
        log_siem_event("APPLICATION_ERROR", "Erreur PostgreSQL pendant une transaction", user["id"])
        return jsonify(error="Erreur lors de l'enregistrement de la transaction."), 500


@app.post("/api/demo/deposit")
@api_mutation
def api_demo_deposit(user):
    try:
        payload = read_json()
        with connect() as connection:
            details = execute_demo_deposit(connection, user, payload.get("amount"))
            state = state_with_csrf(connection, user)
        log_siem_event("DEMO_DEPOSIT", details, user["id"])
        return jsonify(state)
    except (ValueError, TypeError) as error:
        log_siem_event("DEPOSIT_REJECTED", str(error), user["id"])
        return jsonify(error=str(error)), 400
    except psycopg.Error:
        app.logger.exception("Erreur PostgreSQL pendant un dépôt")
        log_siem_event("APPLICATION_ERROR", "Erreur PostgreSQL pendant un dépôt", user["id"])
        return jsonify(error="Erreur lors de l'enregistrement du dépôt."), 500


@app.post("/api/demo/convert")
@api_mutation
def api_demo_convert(user):
    try:
        payload = read_json()
        with connect() as connection:
            details = execute_demo_conversion(connection, user, payload)
            state = state_with_csrf(connection, user)
        log_siem_event("DEMO_CURRENCY_CONVERTED", details, user["id"])
        return jsonify(state)
    except (ValueError, TypeError) as error:
        log_siem_event("CURRENCY_CONVERSION_REJECTED", str(error), user["id"])
        return jsonify(error=str(error)), 400
    except psycopg.Error:
        app.logger.exception("Erreur PostgreSQL pendant une conversion de devises")
        log_siem_event(
            "APPLICATION_ERROR",
            "Erreur PostgreSQL pendant une conversion de devises",
            user["id"],
        )
        return jsonify(error="Erreur lors de l'enregistrement de la conversion."), 500


@app.post("/api/reset")
@api_mutation
def api_reset(user):
    if user["role"] != "SUPERADMIN":
        log_siem_event("ACCESS_DENIED", "Tentative de réinitialisation non autorisée.", user["id"])
        record_audit("ACCESS_DENIED", "Tentative de réinitialisation non autorisée.")
        return jsonify(error="Accès réservé à l’administration."), 403
    try:
        with connect() as connection:
            # audit_logs n'est volontairement jamais effacé : la trace doit survivre.
            connection.execute(
                "TRUNCATE transactions, wallets RESTART IDENTITY CASCADE"
            )
            connection.execute(
                "INSERT INTO audit_logs (event, details) VALUES (%s, %s)",
                ("DB_RESET", f"Réinitialisation des portefeuilles et transactions par l'utilisateur {user['id']}."),
            )
            account_rows = connection.execute("SELECT id FROM users").fetchall()
            for account in account_rows:
                connection.execute(
                    """
                    INSERT INTO wallets (user_id, balance_usdt, assets_json, pub_key)
                    VALUES (%s, 10000, %s, %s)
                    """,
                    (
                        account["id"],
                        json.dumps({asset: 0 for asset in ASSETS}),
                        f"SIM-DEMO-{secrets.token_hex(12)}",
                    ),
                )
            state = state_with_csrf(connection, user)
        log_siem_event("DB_RESET", "Réinitialisation des portefeuilles et transactions.", user["id"])
        return jsonify(state)
    except psycopg.Error:
        app.logger.exception("Erreur PostgreSQL pendant la réinitialisation")
        log_siem_event("APPLICATION_ERROR", "Erreur PostgreSQL pendant la réinitialisation", user["id"])
        return jsonify(error="Erreur lors de la réinitialisation de la base."), 500


@app.put("/api/state")
@api_mutation
def api_state_update(user):
    log_siem_event(
        "ACCESS_DENIED",
        "Modification directe de l'état désactivée; utiliser les opérations dédiées.",
        user["id"],
    )
    record_audit("ACCESS_DENIED", "Modification directe de l'état refusée.")
    return jsonify(error="La modification directe de la base est désactivée."), 403


@app.errorhandler(404)
def handle_not_found(error):
    if request.path.startswith("/api/"):
        log_siem_event("ACCESS_DENIED", f"Route API inconnue : {request.path}")
        return jsonify(error="Route inconnue."), 404
    return error


@app.errorhandler(413)
def handle_large_request(_error):
    log_siem_event("REQUEST_REJECTED", "Corps de requête trop volumineux.")
    return jsonify(error="Corps de requête trop volumineux."), 413


@app.errorhandler(400)
@app.errorhandler(415)
def handle_invalid_request(error):
    log_siem_event("REQUEST_REJECTED", error.description)
    return jsonify(error=error.description), error.code


@app.errorhandler(psycopg.Error)
def handle_database_error(error):
    app.logger.error("Erreur PostgreSQL non gérée: %s", error, exc_info=True)
    log_siem_event("APPLICATION_ERROR", "Erreur PostgreSQL non gérée.")
    if request.path.startswith("/api/"):
        return jsonify(error="Erreur lors de l'accès à la base de données."), 500
    return "Erreur lors de l'accès à la base de données.", 500


@app.after_request
def add_security_headers(response):
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
    response.headers.setdefault("Cross-Origin-Opener-Policy", "same-origin")
    response.headers.setdefault("Cross-Origin-Resource-Policy", "same-origin")
    response.headers.setdefault(
        "Content-Security-Policy",
        "default-src 'self'; base-uri 'self'; object-src 'none'; "
        "frame-ancestors 'none'; form-action 'self'; "
        "script-src 'self' https://cdn.jsdelivr.net/npm/chart.js@4.4.7/dist/chart.umd.min.js; "
        "style-src 'self' https://cdnjs.cloudflare.com; "
        "font-src 'self' https://cdnjs.cloudflare.com data:; "
        "img-src 'self' data:; connect-src 'self'",
    )
    if request.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
    if app.config["SESSION_COOKIE_SECURE"]:
        # Ignoré par les navigateurs en HTTP clair, donc sans risque même derrière un proxy.
        response.headers.setdefault(
            "Strict-Transport-Security", "max-age=31536000; includeSubDomains"
        )
    return response


def validate_configuration():
    secret_key = os.environ.get("FLASK_SECRET_KEY", "")
    if len(secret_key) < 32:
        raise RuntimeError(
            "FLASK_SECRET_KEY doit être défini avec une valeur aléatoire d'au moins 32 caractères."
        )
    host = os.environ.get("HOST", "127.0.0.1")
    if APP_ENV != "development" and not app.config["SESSION_COOKIE_SECURE"]:
        raise RuntimeError(
            "Les cookies Secure sont obligatoires hors du mode de développement local."
        )
    if host not in ("127.0.0.1", "localhost", "::1") and not app.config["SESSION_COOKIE_SECURE"]:
        raise RuntimeError(
            "COOKIE_SECURE=1 est obligatoire pour exposer le site; configure HTTPS sur la VM."
        )


def bootstrap():
    """Validation de la configuration et schéma BDD ; appelé par wsgi.py (gunicorn, etc.)."""
    validate_configuration()
    initialize_database()


if __name__ == "__main__":
    if len(sys.argv) > 2 or (len(sys.argv) == 2 and sys.argv[1] != "create-admin"):
        raise SystemExit("Usage: python server.py [create-admin]")
    if len(sys.argv) == 2:
        initialize_database()
        create_admin_interactive()
        raise SystemExit(0)
    bootstrap()
    host = os.environ.get("HOST", "127.0.0.1")
    port = int(os.environ.get("PORT", "8000"))
    print(f"ApexCrypto Lab disponible sur http://{host}:{port}")
    app.run(host=host, port=port, debug=False)
