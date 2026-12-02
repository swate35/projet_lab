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
import time
from functools import wraps
from getpass import getpass
from logging.handlers import RotatingFileHandler
from pathlib import Path
from threading import Lock

import psycopg
from dotenv import load_dotenv
from flask import (
    Flask,
    Response,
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
BASE_CURRENCY = "EUR"
# Les soldes et le trading sont tenus en EUR. Ces taux (unités de devise pour 1 EUR)
# servent uniquement à l'affichage choisi par l'utilisateur (taux simulés).
DISPLAY_RATES = {"EUR": 1.0, "USD": 1.08, "USDT": 1.08}
CANDLE_TIMEFRAMES = {"1m": 60, "5m": 300, "15m": 900, "1h": 3600}
CANDLE_LIMIT = 150
STREAM_TICK_SECONDS = 0.5
STREAM_MAX_PER_USER = 4
MARKET_CACHE_SECONDS = 0.8
DAILY_STATS_CACHE_SECONDS = 30
HISTORY_FULL_RES_HOURS = 6
HISTORY_RETENTION_DAYS = 7
BACKFILL_MIN_ROWS = 1500
INSECURE_LAB_HTTP = os.environ.get("ALLOW_INSECURE_HTTP", "0") == "1"
AVATAR_MAX_BYTES = 400_000
AVATAR_TYPES = {"image/png", "image/jpeg", "image/webp"}
EUR_MIGRATION = "fold-fiat-balances-into-eur-v1"
PASSWORD_ITERATIONS = 600_000
LEGACY_PASSWORD_ITERATIONS = 260_000
MIN_TRADE_AMOUNT = 1e-8
TRADE_FEE_RATE = 0.001
MAX_PRICE_IMPACT = 0.001
MAX_DEMO_BALANCE_EUR = 1_000_000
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
MARKET_TICK_INTERVAL_SECONDS = 1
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
# Hors développement, les cookies sont Secure (HTTPS). Une VM de laboratoire jointe
# par adresse IP en HTTP clair doit l'accepter explicitement avec ALLOW_INSECURE_HTTP=1.
cookie_secure = (
    os.environ.get("COOKIE_SECURE", "0") == "1"
    if APP_ENV == "development" or INSECURE_LAB_HTTP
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
                balance_usdt DOUBLE PRECISION NOT NULL DEFAULT 0
                    CHECK (balance_usdt >= 0),
                balance_eur DOUBLE PRECISION NOT NULL DEFAULT 10000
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
            "ALTER TABLE wallets ALTER COLUMN balance_usdt SET DEFAULT 0",
            "ALTER TABLE wallets ALTER COLUMN balance_eur SET DEFAULT 10000",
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
                fee DOUBLE PRECISION NOT NULL DEFAULT 0 CHECK (fee >= 0),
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
            "ALTER TABLE transactions ADD COLUMN IF NOT EXISTS fee DOUBLE PRECISION NOT NULL DEFAULT 0",
            """
            CREATE TABLE IF NOT EXISTS user_avatars (
                user_id BIGINT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
                content_type VARCHAR(32) NOT NULL,
                data BYTEA NOT NULL,
                updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
            """,
            """
            CREATE INDEX IF NOT EXISTS transactions_user_idx
                ON transactions (user_id, id DESC)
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
        backfill_market_history(connection)
        migrate_demo_accounts(connection)
        migrate_wallets_to_eur(connection)


def backfill_market_history(connection):
    """Historique fictif réaliste pour que les bougies (1m à 1h) soient lisibles dès le
    premier lancement : marche aléatoire à régimes, calculée en remontant le temps depuis
    le premier cours connu. Ne s'applique que si l'historique d'un actif est maigre."""
    now = datetime.now(timezone.utc)
    for (symbol,) in [(row["symbol"],) for row in connection.execute("SELECT symbol FROM cryptos").fetchall()]:
        stats = connection.execute(
            "SELECT COUNT(*) AS n, MIN(recorded_at) AS first FROM market_price_history WHERE symbol = %s",
            (symbol,),
        ).fetchone()
        if stats["n"] >= BACKFILL_MIN_ROWS or stats["first"] is None:
            continue
        first_price = connection.execute(
            "SELECT price FROM market_price_history WHERE symbol = %s ORDER BY recorded_at, id LIMIT 1",
            (symbol,),
        ).fetchone()["price"]
        rows = []
        moment = stats["first"]
        horizon = now - timedelta(days=HISTORY_RETENTION_DAYS)
        price = first_price
        drift = 0.0
        step_index = 0
        while True:
            age_hours = (now - moment).total_seconds() / 3600
            step = 10 if age_hours < HISTORY_FULL_RES_HOURS else 60
            moment -= timedelta(seconds=step)
            if moment < horizon:
                break
            if step_index % 400 == 0:
                drift = random.uniform(-0.00006, 0.00006) * (step / 10)
            step_index += 1
            change = random.gauss(drift, 0.0009 * (step / 10) ** 0.5)
            price = min(max(price / (1 + change), first_price * 0.6), first_price * 1.6)
            rows.append((symbol, price, moment))
        with connection.cursor() as cursor:
            cursor.executemany(
                "INSERT INTO market_price_history (symbol, price, recorded_at) VALUES (%s, %s, %s)",
                rows,
            )


def migrate_wallets_to_eur(connection):
    """Le trading passe de l'USDT à l'EUR : les anciens soldes USDT/USD sont
    reportés tels quels sur le solde EUR (monnaie fictive, relabellisée)."""
    done = connection.execute(
        "SELECT version FROM app_migrations WHERE version = %s", (EUR_MIGRATION,)
    ).fetchone()
    if done:
        return
    connection.execute(
        """
        UPDATE wallets
        SET balance_eur = balance_eur + balance_usdt + balance_usd,
            balance_usdt = 0,
            balance_usd = 0
        """
    )
    connection.execute(
        "UPDATE transactions SET pair = REPLACE(pair, '/USDT', '/EUR') WHERE pair LIKE '%%/USDT'"
    )
    connection.execute("INSERT INTO app_migrations (version) VALUES (%s)", (EUR_MIGRATION,))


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
            INSERT INTO wallets (user_id, balance_eur, assets_json, pub_key)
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


def normalize_wallet(row):
    wallet = dict(row)
    assets = json.loads(wallet.pop("assets_json"))
    # Anciennes colonnes de devises, conservées en base mais plus utilisées.
    wallet.pop("balance_usdt", None)
    wallet.pop("balance_usd", None)
    return {**wallet, **assets}


def normalize_transaction(row):
    transaction = dict(row)
    transaction["timestamp"] = str(transaction["timestamp"])
    return transaction


def read_state(connection, current_user):
    is_admin = current_user["role"] == "SUPERADMIN"
    if is_admin:
        users = connection.execute(
            "SELECT id, username, email, role, created_at FROM users ORDER BY id"
        ).fetchall()
        wallet_rows = connection.execute("SELECT * FROM wallets ORDER BY id").fetchall()
        transaction_rows = connection.execute(
            "SELECT * FROM transactions ORDER BY id DESC LIMIT 1000"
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
            "SELECT * FROM transactions WHERE user_id = %s ORDER BY id DESC LIMIT 500",
            (current_user["id"],),
        ).fetchall()
        audit_rows = []

    normalized_users = []
    for row in users:
        item = dict(row)
        item["created_at"] = str(item["created_at"])
        normalized_users.append(item)

    logs = []
    for row in audit_rows:
        item = dict(row)
        item["timestamp"] = str(item["timestamp"])
        logs.append(item)

    return {
        "users": normalized_users,
        "wallets": [normalize_wallet(row) for row in wallet_rows],
        "transactions": [normalize_transaction(row) for row in transaction_rows],
        "audit_logs": logs,
    }


def read_account(connection, user_id):
    """Portefeuille et ordres d'un seul utilisateur (flux temps réel)."""
    wallet_row = connection.execute(
        "SELECT * FROM wallets WHERE user_id = %s", (user_id,)
    ).fetchone()
    transaction_rows = connection.execute(
        "SELECT * FROM transactions WHERE user_id = %s ORDER BY id DESC LIMIT 200",
        (user_id,),
    ).fetchall()
    return {
        "wallet": normalize_wallet(wallet_row) if wallet_row else None,
        "transactions": [normalize_transaction(row) for row in transaction_rows],
    }


_market_cache = {"at": 0.0, "data": None, "daily_at": 0.0, "daily": None}
_market_cache_lock = Lock()


def read_daily_stats(connection):
    """Statistiques 24 h (lourdes) : recalculées au plus toutes les 30 s."""
    now = time.monotonic()
    if _market_cache["daily"] is not None and now - _market_cache["daily_at"] < DAILY_STATS_CACHE_SECONDS:
        return _market_cache["daily"]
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
    daily = (
        {row["symbol"]: row for row in daily_rows},
        {row["symbol"]: row["price"] for row in opening_rows},
        {row["pair"]: row["volume"] for row in volume_rows},
    )
    _market_cache["daily"] = daily
    _market_cache["daily_at"] = now
    return daily


def read_market(connection):
    crypto_rows = connection.execute(
        "SELECT symbol, name, current_price FROM cryptos ORDER BY symbol"
    ).fetchall()
    recent_trade_rows = connection.execute(
        """
        SELECT pair, side, amount, price, timestamp
        FROM transactions
        ORDER BY id DESC
        LIMIT 40
        """
    ).fetchall()
    daily_stats, opening_prices, volumes = read_daily_stats(connection)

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
                "high24h": max(stats.get("high_price", price), price),
                "low24h": min(stats.get("low_price", price), price),
                "volume24h": volumes.get(f"{symbol}/{BASE_CURRENCY}", 0),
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
    return {
        "assets": assets,
        "recent_trades": recent_trades,
        "server_time": int(time.time() * 1000),
    }


def get_market_snapshot(connection):
    """Instantané partagé : au plus une lecture SQL par processus et par ~0,8 s,
    quel que soit le nombre de clients connectés."""
    with _market_cache_lock:
        now = time.monotonic()
        if _market_cache["data"] is not None and now - _market_cache["at"] < MARKET_CACHE_SECONDS:
            return {**_market_cache["data"], "server_time": int(time.time() * 1000)}
        data = read_market(connection)
        _market_cache["data"] = data
        _market_cache["at"] = now
        return data


def invalidate_market_cache():
    with _market_cache_lock:
        _market_cache.update(at=0.0, data=None, daily_at=0.0, daily=None)


def read_candles(connection, symbol, timeframe):
    seconds = CANDLE_TIMEFRAMES[timeframe]
    lookback = min(HISTORY_RETENTION_DAYS * 24 * 3600, seconds * CANDLE_LIMIT)
    rows = connection.execute(
        """
        SELECT FLOOR(EXTRACT(EPOCH FROM recorded_at) / %s)::BIGINT AS bucket,
               (ARRAY_AGG(price ORDER BY recorded_at, id))[1] AS open,
               MAX(price) AS high,
               MIN(price) AS low,
               (ARRAY_AGG(price ORDER BY recorded_at DESC, id DESC))[1] AS close
        FROM market_price_history
        WHERE symbol = %s AND recorded_at >= NOW() - (%s * INTERVAL '1 second')
        GROUP BY bucket
        ORDER BY bucket
        """,
        (seconds, symbol, lookback),
    ).fetchall()
    return [
        {
            "t": int(row["bucket"]) * seconds * 1000,
            "o": row["open"],
            "h": row["high"],
            "l": row["low"],
            "c": row["close"],
        }
        for row in rows
    ]


def advance_market(connection):
    # Lecture sans verrou d'abord : la plupart des appels n'ont rien à écrire.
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
        change = random.uniform(-0.0006, 0.0006)
        if random.random() < 0.002:
            change += random.choice((-1, 1)) * random.uniform(0.002, 0.006)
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
        # Au-delà de 6 h on ne garde qu'un point par minute, au-delà de 7 jours rien.
        connection.execute(
            """
            DELETE FROM market_price_history
            WHERE recorded_at < %s - make_interval(hours => %s)
              AND id NOT IN (
                  SELECT MAX(id) FROM market_price_history
                  WHERE recorded_at < %s - make_interval(hours => %s)
                  GROUP BY symbol, FLOOR(EXTRACT(EPOCH FROM recorded_at) / 60)
              )
            """,
            (now, HISTORY_FULL_RES_HOURS, now, HISTORY_FULL_RES_HOURS),
        )
        connection.execute(
            "DELETE FROM market_price_history WHERE recorded_at < %s - make_interval(days => %s)",
            (now, HISTORY_RETENTION_DAYS),
        )
        connection.execute(
            "UPDATE market_state SET last_pruned_at = %s WHERE id = 1",
            (now,),
        )
    return True


def read_avatar_version(connection, user_id):
    row = connection.execute(
        "SELECT EXTRACT(EPOCH FROM updated_at)::BIGINT AS version FROM user_avatars WHERE user_id = %s",
        (user_id,),
    ).fetchone()
    return row["version"] if row else None


def state_with_csrf(connection, user):
    return {
        **read_state(connection, user),
        "market": read_market(connection),
        "fiat_rates": dict(DISPLAY_RATES),
        "base_currency": BASE_CURRENCY,
        "csrf_token": session["csrf_token"],
        "current_user": {**user, "avatar_version": read_avatar_version(connection, user["id"])},
    }


def validate_trade(order):
    pair = str(order.get("pair", "")).upper()
    asset = pair[:-4] if pair.endswith(f"/{BASE_CURRENCY}") else ""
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
    balance_eur = wallet["balance_eur"]
    if side == "BUY":
        if balance_eur < total + fee:
            raise ValueError("Solde EUR insuffisant.")
        balance_eur = round(balance_eur - total - fee, 8)
        assets[asset] = asset_balance + amount
    else:
        if asset_balance < amount:
            raise ValueError(f"Solde {asset.upper()} insuffisant.")
        assets[asset] = asset_balance - amount
        balance_eur = round(balance_eur + total - fee, 8)

    connection.execute(
        "UPDATE wallets SET balance_eur = %s, assets_json = %s WHERE user_id = %s",
        (balance_eur, json.dumps(assets), user["id"]),
    )
    connection.execute(
        """
        INSERT INTO transactions (user_id, pair, side, amount, price, total, note, fee)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
        """,
        (user["id"], pair, side, amount, price, total, note, fee),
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
    details = f"{side} {amount} {pair} à {price} EUR (frais {fee} EUR)"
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
        UPDATE wallets SET balance_eur = balance_eur + %s
        WHERE user_id = %s AND balance_eur + %s <= %s
        """,
        (amount, user["id"], amount, MAX_DEMO_BALANCE_EUR),
    )
    if cursor.rowcount != 1:
        raise ValueError("Portefeuille introuvable ou plafond de démonstration atteint.")
    details = f"Dépôt fictif de {amount} EUR"
    connection.execute(
        "INSERT INTO audit_logs (event, details) VALUES (%s, %s)",
        ("DEMO_DEPOSIT", details),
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
    with connect() as connection:
        state = state_with_csrf(connection, user)
    public_user = {key: value for key, value in state["current_user"].items() if key != "auth_version"}
    state["current_user"] = public_user
    return jsonify(user=public_user, state=state)


@app.get("/")
def index():
    return render_template("index.html")


@app.get("/assets/<path:filename>")
def asset(filename):
    if filename not in {"app.js", "styles.css", "tailwind.css", "logo.svg"}:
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
        return jsonify(market=get_market_snapshot(connection))


@app.get("/api/market/candles")
def api_market_candles():
    user, error = require_user()
    if error:
        return error
    symbol = request.args.get("symbol", "").upper()
    timeframe = request.args.get("tf", "1m")
    if symbol.lower() not in ASSETS or timeframe not in CANDLE_TIMEFRAMES:
        return jsonify(error="Actif ou période invalide."), 400
    with connect() as connection:
        advance_market(connection)
        candles = read_candles(connection, symbol, timeframe)
    return jsonify(
        symbol=symbol,
        timeframe=timeframe,
        seconds=CANDLE_TIMEFRAMES[timeframe],
        candles=candles,
        server_time=int(time.time() * 1000),
    )


_stream_counts = {}
_stream_lock = Lock()


def acquire_stream(user_id):
    with _stream_lock:
        if _stream_counts.get(user_id, 0) >= STREAM_MAX_PER_USER:
            return False
        _stream_counts[user_id] = _stream_counts.get(user_id, 0) + 1
        return True


def release_stream(user_id):
    with _stream_lock:
        remaining = _stream_counts.get(user_id, 1) - 1
        if remaining <= 0:
            _stream_counts.pop(user_id, None)
        else:
            _stream_counts[user_id] = remaining


def sse_message(event, payload):
    data = json.dumps(payload, separators=(",", ":"), default=str)
    return f"event: {event}\ndata: {data}\n\n"


def stream_events(user, auth_version):
    """Générateur SSE : pousse le marché, le compte (et, pour l'admin, l'inspecteur
    de base) dès qu'une valeur change. Une seule connexion SQL par flux."""
    user_id = user["id"]
    is_admin = user["role"] == "SUPERADMIN"
    started = time.monotonic()
    last = {}
    idle = 0
    yield "retry: 2000\n\n"
    try:
        with psycopg.connect(DATABASE_URL, row_factory=dict_row, autocommit=True) as connection:
            while time.monotonic() - started < SESSION_TTL - 30:
                row = connection.execute(
                    "SELECT auth_version FROM users WHERE id = %s", (user_id,)
                ).fetchone()
                if row is None or row["auth_version"] != auth_version:
                    yield sse_message("revoked", {})
                    return
                with connection.transaction():
                    advance_market(connection)
                payloads = {
                    "market": get_market_snapshot(connection),
                    "account": read_account(connection, user_id),
                }
                if is_admin:
                    payloads["admin"] = read_state(connection, user)
                sent = False
                for event, payload in payloads.items():
                    comparable = json.dumps(
                        {k: v for k, v in payload.items() if k != "server_time"},
                        sort_keys=True,
                        default=str,
                    )
                    if last.get(event) != comparable:
                        last[event] = comparable
                        yield sse_message(event, payload)
                        sent = True
                idle = 0 if sent else idle + 1
                if idle >= 10:
                    yield ": keepalive\n\n"
                    idle = 0
                time.sleep(STREAM_TICK_SECONDS)
    except psycopg.Error:
        app.logger.exception("Erreur PostgreSQL dans le flux temps réel")
        yield sse_message("error", {"message": "Flux interrompu."})
    finally:
        release_stream(user_id)


@app.get("/api/stream")
def api_stream():
    user, error = require_user()
    if error:
        return error
    if not acquire_stream(user["id"]):
        log_siem_event("RATE_LIMITED", "Trop de flux temps réel ouverts.", user["id"])
        return jsonify(error="Trop de connexions temps réel ouvertes."), 429
    response = Response(
        stream_events(user, session.get("auth_version")),
        mimetype="text/event-stream",
    )
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Accel-Buffering"] = "no"
    return response


def can_read_wallet(requester, target_user_id):
    """Politique d'accès aux portefeuilles : le sien, ou tout si SUPERADMIN."""
    return requester["id"] == target_user_id or requester["role"] == "SUPERADMIN"


@app.get("/api/wallet/<int:user_id>")
def api_wallet(user_id):
    user, error = require_user()
    if error:
        return error
    if not can_read_wallet(user, user_id):
        log_siem_event("IDOR_BLOCKED", f"Lecture refusée du portefeuille {user_id}.", user["id"])
        record_audit("IDOR_BLOCKED", f"Utilisateur {user['id']} -> portefeuille {user_id}")
        return jsonify(error="Accès refusé."), 403
    with connect() as connection:
        wallet = read_account(connection, user_id)["wallet"]
    if wallet is None:
        return jsonify(error="Portefeuille introuvable."), 404
    return jsonify(wallet=wallet)


@app.post("/api/admin/idor-check")
@api_mutation
def api_admin_idor_check(user):
    """Réservé aux admins : évalue la politique d'accès réelle de /api/wallet/<id>
    pour un autre compte, sans lire de données."""
    if user["role"] != "SUPERADMIN":
        log_siem_event("ACCESS_DENIED", "Test IDOR réservé à l'administration.", user["id"])
        return jsonify(error="Accès réservé à l’administration."), 403
    try:
        payload = read_json()
        requester_id = payload.get("requester_id")
        target_id = payload.get("target_id")
        if any(isinstance(v, bool) or not isinstance(v, int) for v in (requester_id, target_id)):
            raise ValueError("Les identifiants doivent être des entiers.")
        with connect() as connection:
            requester = connection.execute(
                "SELECT id, username, role FROM users WHERE id = %s", (requester_id,)
            ).fetchone()
            target = connection.execute(
                "SELECT id FROM users WHERE id = %s", (target_id,)
            ).fetchone()
        if requester is None or target is None:
            raise ValueError("Compte introuvable.")
        allowed = can_read_wallet(requester, target_id)
        verdict = "AUTORISÉ" if allowed else "BLOQUÉ"
        log_siem_event(
            "IDOR_CHECK",
            f"Compte {requester_id} ({requester['role']}) -> portefeuille {target_id} : {verdict}",
            user["id"],
        )
        return jsonify(
            allowed=allowed,
            requester={
                "id": requester["id"],
                "username": requester["username"],
                "role": requester["role"],
            },
            target_id=target_id,
        )
    except (ValueError, TypeError) as error:
        return jsonify(error=str(error)), 400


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
                INSERT INTO wallets (user_id, balance_eur, assets_json, pub_key)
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
        invalidate_market_cache()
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
                    INSERT INTO wallets (user_id, balance_eur, assets_json, pub_key)
                    VALUES (%s, 10000, %s, %s)
                    """,
                    (
                        account["id"],
                        json.dumps({asset: 0 for asset in ASSETS}),
                        f"SIM-DEMO-{secrets.token_hex(12)}",
                    ),
                )
            state = state_with_csrf(connection, user)
        invalidate_market_cache()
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


def detect_image_type(data):
    """Type d'image d'après les octets (jamais d'après l'en-tête envoyé par le client)."""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


@app.get("/api/account/avatar")
def api_avatar_get():
    user, error = require_user()
    if error:
        return error
    with connect() as connection:
        row = connection.execute(
            "SELECT content_type, data FROM user_avatars WHERE user_id = %s", (user["id"],)
        ).fetchone()
    if row is None:
        return jsonify(error="Aucune photo de profil."), 404
    response = Response(bytes(row["data"]), mimetype=row["content_type"])
    response.headers["Cache-Control"] = "private, max-age=3600"
    response.headers["Content-Disposition"] = "inline"
    return response


@app.post("/api/account/avatar")
@api_mutation
def api_avatar_set(user):
    data = request.get_data(cache=False)
    if not data or len(data) > AVATAR_MAX_BYTES:
        return jsonify(error="Image vide ou trop lourde (400 Ko maximum)."), 400
    content_type = detect_image_type(data)
    if content_type not in AVATAR_TYPES:
        log_siem_event("REQUEST_REJECTED", "Photo de profil refusée : format non pris en charge.", user["id"])
        return jsonify(error="Format d'image non pris en charge (PNG, JPEG ou WebP)."), 400
    with connect() as connection:
        connection.execute(
            """
            INSERT INTO user_avatars (user_id, content_type, data, updated_at)
            VALUES (%s, %s, %s, NOW())
            ON CONFLICT (user_id) DO UPDATE
            SET content_type = EXCLUDED.content_type, data = EXCLUDED.data, updated_at = NOW()
            """,
            (user["id"], content_type, data),
        )
        version = read_avatar_version(connection, user["id"])
    log_siem_event("AVATAR_UPDATED", f"Photo de profil mise à jour ({len(data)} octets).", user["id"])
    return jsonify(avatar_version=version)


@app.delete("/api/account/avatar")
@api_mutation
def api_avatar_delete(user):
    with connect() as connection:
        connection.execute("DELETE FROM user_avatars WHERE user_id = %s", (user["id"],))
    log_siem_event("AVATAR_REMOVED", "Photo de profil supprimée.", user["id"])
    return jsonify(avatar_version=None)


def check_current_password(connection, user, password):
    """Vérifie le mot de passe actuel avec limitation des essais par (compte, IP)."""
    if auth_rate_limit(connection, "account", user["username"], 5, 20, 15):
        log_siem_event("RATE_LIMITED", "Trop d'essais de mot de passe sur le compte.", user["id"])
        return "limited"
    row = connection.execute(
        "SELECT password_hash FROM users WHERE id = %s", (user["id"],)
    ).fetchone()
    valid = isinstance(password, str) and row is not None and verify_password(password, row["password_hash"])
    record_auth_attempt(connection, "account", user["username"], valid)
    return "ok" if valid else "invalid"


@app.post("/api/account/email")
@api_mutation
def api_account_email(user):
    try:
        payload = read_json()
        email = str(payload.get("email", "")).strip().lower()
        if len(email) > 254 or not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
            raise ValueError("Adresse e-mail invalide.")
        with connect() as connection:
            status = check_current_password(connection, user, payload.get("password"))
            if status == "limited":
                return jsonify(error="Trop de tentatives. Réessaie dans quelques minutes."), 429
            if status == "invalid":
                log_siem_event("ACCOUNT_CHANGE_FAILED", "Changement d'e-mail : mot de passe incorrect.", user["id"])
                return jsonify(error="Mot de passe actuel incorrect."), 403
            connection.execute("UPDATE users SET email = %s WHERE id = %s", (email, user["id"]))
        log_siem_event("EMAIL_CHANGED", "Adresse e-mail modifiée.", user["id"])
        record_audit("EMAIL_CHANGED", f"Utilisateur {user['id']} a changé son e-mail.")
        return jsonify(email=email)
    except psycopg.errors.UniqueViolation:
        return jsonify(error="Cette adresse e-mail est déjà utilisée."), 409
    except (ValueError, TypeError) as error:
        return jsonify(error=str(error)), 400


@app.post("/api/account/password")
@api_mutation
def api_account_password(user):
    try:
        payload = read_json()
        new_password = payload.get("new_password")
        validate_new_password(new_password, user["username"])
        with connect() as connection:
            status = check_current_password(connection, user, payload.get("current_password"))
            if status == "limited":
                return jsonify(error="Trop de tentatives. Réessaie dans quelques minutes."), 429
            if status == "invalid":
                log_siem_event("ACCOUNT_CHANGE_FAILED", "Changement de mot de passe : mot de passe actuel incorrect.", user["id"])
                return jsonify(error="Mot de passe actuel incorrect."), 403
            row = connection.execute(
                "UPDATE users SET password_hash = %s, auth_version = auth_version + 1 WHERE id = %s RETURNING auth_version",
                (hash_password(new_password), user["id"]),
            ).fetchone()
        # Les autres sessions sont révoquées ; celle-ci reste ouverte.
        session["auth_version"] = row["auth_version"]
        log_siem_event("PASSWORD_CHANGED", "Mot de passe modifié, autres sessions révoquées.", user["id"])
        record_audit("PASSWORD_CHANGED", f"Utilisateur {user['id']} a changé son mot de passe.")
        return jsonify(ok=True)
    except (ValueError, TypeError) as error:
        return jsonify(error=str(error)), 400


def admin_mutation(view):
    """Mutation réservée aux SUPERADMIN (CSRF, limitation, journal en cas de refus)."""

    @wraps(view)
    @api_mutation
    def wrapped(user, *args, **kwargs):
        if user["role"] != "SUPERADMIN":
            log_siem_event("ACCESS_DENIED", f"Action d'administration refusée sur {request.path}.", user["id"])
            record_audit("ACCESS_DENIED", f"Action d'administration refusée sur {request.path} (utilisateur {user['id']}).")
            return jsonify(error="Accès réservé à l’administration."), 403
        return view(user, *args, **kwargs)

    return wrapped


def admin_target(connection, target_id):
    return connection.execute(
        "SELECT id, username, role FROM users WHERE id = %s FOR UPDATE", (target_id,)
    ).fetchone()


def admin_done(connection, admin, event, details):
    log_siem_event(event, details, admin["id"])
    connection.execute("INSERT INTO audit_logs (event, details) VALUES (%s, %s)", (event, details[:2000]))
    return jsonify(read_state(connection, admin))


@app.post("/api/admin/users/<int:target_id>/role")
@admin_mutation
def api_admin_set_role(user, target_id):
    try:
        role = read_json().get("role")
        if role not in ("TRADER", "SUPERADMIN"):
            raise ValueError("Rôle invalide.")
        with connect() as connection:
            target = admin_target(connection, target_id)
            if target is None:
                return jsonify(error="Utilisateur introuvable."), 404
            if target_id == user["id"]:
                return jsonify(error="Tu ne peux pas modifier ton propre rôle."), 400
            connection.execute(
                "UPDATE users SET role = %s, auth_version = auth_version + 1 WHERE id = %s", (role, target_id)
            )
            return admin_done(
                connection, user, "ADMIN_ROLE_CHANGED",
                f"Rôle de {target['username']} (#{target_id}) : {target['role']} -> {role}.",
            )
    except (ValueError, TypeError) as error:
        return jsonify(error=str(error)), 400


@app.post("/api/admin/users/<int:target_id>/balance")
@admin_mutation
def api_admin_set_balance(user, target_id):
    try:
        amount = read_json().get("balance_eur")
        if isinstance(amount, bool) or not isinstance(amount, (int, float)) or not math.isfinite(amount):
            raise ValueError("Montant invalide.")
        if not 0 <= amount <= MAX_DEMO_BALANCE_EUR:
            raise ValueError(f"Le solde doit être compris entre 0 et {MAX_DEMO_BALANCE_EUR:,} EUR.".replace(",", " "))
        amount = round(float(amount), 2)
        with connect() as connection:
            target = admin_target(connection, target_id)
            if target is None:
                return jsonify(error="Utilisateur introuvable."), 404
            connection.execute("UPDATE wallets SET balance_eur = %s WHERE user_id = %s", (amount, target_id))
            return admin_done(
                connection, user, "ADMIN_BALANCE_SET",
                f"Solde de {target['username']} (#{target_id}) fixé à {amount:.2f} EUR.",
            )
    except (ValueError, TypeError) as error:
        return jsonify(error=str(error)), 400


@app.post("/api/admin/users/<int:target_id>/revoke-sessions")
@admin_mutation
def api_admin_revoke_sessions(user, target_id):
    with connect() as connection:
        target = admin_target(connection, target_id)
        if target is None:
            return jsonify(error="Utilisateur introuvable."), 404
        connection.execute("UPDATE users SET auth_version = auth_version + 1 WHERE id = %s", (target_id,))
        if target_id == user["id"]:
            session["auth_version"] = connection.execute(
                "SELECT auth_version FROM users WHERE id = %s", (target_id,)
            ).fetchone()["auth_version"]
        return admin_done(
            connection, user, "ADMIN_SESSIONS_REVOKED",
            f"Sessions de {target['username']} (#{target_id}) révoquées.",
        )


@app.post("/api/admin/users/<int:target_id>/password")
@admin_mutation
def api_admin_set_password(user, target_id):
    try:
        password = read_json().get("new_password")
        with connect() as connection:
            target = admin_target(connection, target_id)
            if target is None:
                return jsonify(error="Utilisateur introuvable."), 404
            if target_id == user["id"]:
                return jsonify(error="Utilise la page Compte pour ton propre mot de passe."), 400
            validate_new_password(password, target["username"])
            connection.execute(
                "UPDATE users SET password_hash = %s, auth_version = auth_version + 1 WHERE id = %s",
                (hash_password(password), target_id),
            )
            return admin_done(
                connection, user, "ADMIN_PASSWORD_RESET",
                f"Mot de passe de {target['username']} (#{target_id}) réinitialisé, sessions révoquées.",
            )
    except (ValueError, TypeError) as error:
        return jsonify(error=str(error)), 400


@app.delete("/api/admin/users/<int:target_id>")
@admin_mutation
def api_admin_delete_user(user, target_id):
    with connect() as connection:
        target = admin_target(connection, target_id)
        if target is None:
            return jsonify(error="Utilisateur introuvable."), 404
        if target_id == user["id"]:
            return jsonify(error="Tu ne peux pas supprimer ton propre compte."), 400
        connection.execute("DELETE FROM users WHERE id = %s", (target_id,))
        return admin_done(
            connection, user, "ADMIN_USER_DELETED",
            f"Compte {target['username']} (#{target_id}, {target['role']}) supprimé.",
        )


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
    if APP_ENV != "development" and not INSECURE_LAB_HTTP and not app.config["SESSION_COOKIE_SECURE"]:
        raise RuntimeError(
            "Les cookies Secure sont obligatoires hors du mode de développement local "
            "(sauf VM de laboratoire privée : ALLOW_INSECURE_HTTP=1)."
        )
    if (
        host not in ("127.0.0.1", "localhost", "::1")
        and not INSECURE_LAB_HTTP
        and not app.config["SESSION_COOKIE_SECURE"]
    ):
        raise RuntimeError(
            "COOKIE_SECURE=1 est obligatoire pour exposer le site; configure HTTPS sur la VM "
            "ou, pour une VM de laboratoire privée en HTTP, définis ALLOW_INSECURE_HTTP=1."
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
    app.run(host=host, port=port, debug=False, threaded=True)
