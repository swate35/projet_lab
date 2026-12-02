import json
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import server


class FakeCursor:
    rowcount = 1

    def __init__(self, row=None, rows=None):
        self.row = row
        self.rows = rows or []

    def fetchone(self):
        return self.row

    def fetchall(self):
        return self.rows


class FakeTradeConnection:
    def __init__(self, last_tick_at=None, current_price=10.0):
        self.calls = []
        self.last_tick_at = last_tick_at or datetime.now(timezone.utc)
        self.last_pruned_at = datetime.now(timezone.utc)
        self.current_price = current_price

    def execute(self, query, params=()):
        query = query.strip()
        self.calls.append((query, params))
        if query.startswith("SELECT last_tick_at"):
            return FakeCursor(
                {
                    "last_tick_at": self.last_tick_at,
                    "last_pruned_at": self.last_pruned_at,
                }
            )
        if query.startswith("SELECT symbol, current_price FROM cryptos"):
            return FakeCursor(rows=[{"symbol": "ETH", "current_price": self.current_price}])
        if query.startswith("SELECT current_price FROM cryptos"):
            return FakeCursor({"current_price": self.current_price})
        if "SELECT * FROM wallets" in query:
            return FakeCursor(
                {
                    "assets_json": '{"eth": 1.0}',
                    "balance_eur": 1000.0,
                }
            )
        if query.startswith("UPDATE cryptos SET current_price"):
            self.current_price = params[0]
        return FakeCursor()


class FakeRateLimitConnection:
    def __init__(self, identity_failures, ip_failures):
        self.failures = {
            "identity_failures": identity_failures,
            "ip_failures": ip_failures,
        }

    def execute(self, _query, _params=()):
        return FakeCursor(self.failures)


class FakeAdminConnection:
    def __init__(self, existing_user=None):
        self.calls = []
        self.existing_user = existing_user

    def __enter__(self):
        return self

    def __exit__(self, _exc_type, _exc, _traceback):
        return False

    def execute(self, query, params=()):
        query = query.strip()
        self.calls.append((query, params))
        if query.startswith("SELECT id, username, email FROM users"):
            rows = [self.existing_user] if self.existing_user else []
            return FakeCursor(rows=rows)
        if query.startswith("INSERT INTO users"):
            return FakeCursor({"id": 88})
        return FakeCursor()


class FakeSessionConnection:
    def __init__(self, user):
        self.user = user

    def __enter__(self):
        return self

    def __exit__(self, _exc_type, _exc, _traceback):
        return False

    def execute(self, _query, _params=()):
        return FakeCursor(self.user)


class FakeMigrationConnection:
    def __init__(self):
        self.calls = []

    def execute(self, query, params=()):
        query = query.strip()
        self.calls.append((query, params))
        if query.startswith("SELECT version FROM app_migrations"):
            return FakeCursor()
        return FakeCursor()


class FakeRegistrationConnection:
    def __init__(self):
        self.user = {
            "id": 11,
            "username": "carol",
            "email": "carol@example.org",
            "role": "TRADER",
            "created_at": "2026-11-12 12:00:00+00:00",
            "auth_version": 1,
        }
        self.wallet = {
            "id": 22,
            "user_id": 11,
            "balance_usdt": 0.0,
            "balance_eur": 10000.0,
            "balance_usd": 0.0,
            "assets_json": json.dumps({asset: 0 for asset in server.ASSETS}),
            "pub_key": "SIM-DEMO-test",
        }

    def __enter__(self):
        return self

    def __exit__(self, _exc_type, _exc, _traceback):
        return False

    def execute(self, query, _params=()):
        query = query.strip()
        if query.startswith("SELECT last_tick_at"):
            now = datetime.now(timezone.utc)
            return FakeCursor({"last_tick_at": now, "last_pruned_at": now})
        if query.startswith("SELECT symbol, name, current_price FROM cryptos"):
            rows = [
                {"symbol": symbol, "name": name, "current_price": price}
                for symbol, (name, price) in server.ASSET_PRICES.items()
            ]
            return FakeCursor(rows=rows)
        if "CROSS JOIN LATERAL" in query:
            now = datetime.now(timezone.utc)
            rows = [
                {"symbol": symbol, "price": price, "recorded_at": now}
                for symbol, (_name, price) in server.ASSET_PRICES.items()
            ]
            return FakeCursor(rows=rows)
        if query.startswith("SELECT symbol, MIN(price)"):
            return FakeCursor(
                rows=[
                    {"symbol": symbol, "low_price": price, "high_price": price}
                    for symbol, (_name, price) in server.ASSET_PRICES.items()
                ]
            )
        if query.startswith("SELECT DISTINCT ON (symbol)"):
            return FakeCursor(
                rows=[
                    {"symbol": symbol, "price": price}
                    for symbol, (_name, price) in server.ASSET_PRICES.items()
                ]
            )
        if query.startswith("SELECT") and "COUNT(*) FILTER" in query:
            return FakeCursor({"identity_failures": 0, "ip_failures": 0})
        if query.startswith("INSERT INTO users"):
            return FakeCursor(self.user)
        if query.startswith("SELECT id, username, email, role, created_at FROM users"):
            return FakeCursor(rows=[self.user])
        if query.startswith("SELECT * FROM wallets"):
            return FakeCursor(rows=[self.wallet])
        if query.startswith("SELECT * FROM transactions"):
            return FakeCursor(rows=[])
        if query.startswith("SELECT * FROM audit_logs"):
            return FakeCursor(rows=[])
        return FakeCursor()


class ServerTests(unittest.TestCase):
    def setUp(self):
        server.app.config.update(TESTING=True)
        server.app.secret_key = "test-only-secret-key-not-for-deployments"
        self.client = server.app.test_client()
        server.invalidate_market_cache()
        server._mutation_hits.clear()

    def test_homepage_renders_jinja_asset_urls(self):
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"/assets/app.js", response.data)
        self.assertIn(b"Bienvenue sur Apex", response.data)
        self.assertNotIn(b"admin2026!", response.data)
        self.assertIn("Content-Security-Policy", response.headers)
        self.assertNotIn("'unsafe-eval'", response.headers["Content-Security-Policy"])
        self.assertEqual(response.headers["X-Frame-Options"], "DENY")
        self.assertNotIn(b"cdn.tailwindcss.com", response.data)
        self.assertIn(b"integrity=\"sha384-", response.data)

    def test_registration_password_must_be_at_least_twelve_characters(self):
        response = self.client.post(
            "/api/register",
            json={
                "username": "carol",
                "email": "carol@example.org",
                "password": "short",
            },
        )
        self.assertEqual(response.status_code, 400)

    def test_production_configuration_requires_a_secret_and_https_cookies(self):
        with patch.dict("os.environ", {"FLASK_SECRET_KEY": "", "HOST": "127.0.0.1"}):
            with self.assertRaisesRegex(RuntimeError, "FLASK_SECRET_KEY"):
                server.validate_configuration()
        with patch.dict(
            "os.environ",
            {"FLASK_SECRET_KEY": "a" * 64, "HOST": "0.0.0.0", "COOKIE_SECURE": "0"},
        ), patch.object(server, "APP_ENV", "production"), patch.object(
            server, "INSECURE_LAB_HTTP", False
        ), patch.object(
            server.app,
            "config",
            {**server.app.config, "SESSION_COOKIE_SECURE": False},
        ):
            with self.assertRaisesRegex(RuntimeError, "Secure"):
                server.validate_configuration()

    def test_session_cookies_are_secure_by_default_outside_development(self):
        if server.APP_ENV != "development" and not server.INSECURE_LAB_HTTP:
            self.assertTrue(server.app.config["SESSION_COOKIE_SECURE"])

    def test_auth_rate_limit_blocks_after_the_configured_threshold(self):
        with server.app.test_request_context("/", environ_base={"REMOTE_ADDR": "127.0.0.1"}):
            connection = FakeRateLimitConnection(identity_failures=10, ip_failures=10)
            self.assertTrue(
                server.auth_rate_limit(connection, "login", "carol", 10, 30, 15)
            )

    def test_admin_creation_requires_a_new_long_password(self):
        with patch.object(server, "connect") as connect:
            with self.assertRaisesRegex(ValueError, "16 à 256"):
                server.create_admin("secure_admin", "admin@example.org", "short")
        connect.assert_not_called()

    def test_admin_creation_hashes_password_and_does_not_use_defaults(self):
        connection = FakeAdminConnection()
        with patch.object(server, "connect", return_value=connection), patch.object(
            server, "log_siem_event"
        ):
            server.create_admin(
                "secure_admin",
                "admin@example.org",
                "a-unique-admin-passphrase",
            )

        inserts = [
            params
            for query, params in connection.calls
            if query.startswith("INSERT INTO users")
        ]
        self.assertEqual(len(inserts), 1)
        self.assertEqual(inserts[0][0:2], ("secure_admin", "admin@example.org"))
        self.assertTrue(server.verify_password("a-unique-admin-passphrase", inserts[0][2]))

    def test_admin_reprovisioning_increments_auth_version(self):
        connection = FakeAdminConnection(
            {
                "id": 88,
                "username": "secure_admin",
                "email": "admin@example.org",
            }
        )
        with patch.object(server, "connect", return_value=connection), patch.object(
            server, "log_siem_event"
        ):
            server.create_admin(
                "secure_admin",
                "admin@example.org",
                "a-new-unique-admin-passphrase",
            )

        updates = [
            query
            for query, _params in connection.calls
            if query.startswith("UPDATE users")
        ]
        self.assertEqual(len(updates), 1)
        self.assertIn("auth_version = auth_version + 1", updates[0])

    def test_api_state_rejects_and_clears_a_revoked_session(self):
        user = {
            "id": 88,
            "username": "secure_admin",
            "email": "admin@example.org",
            "role": "SUPERADMIN",
            "created_at": "2026-11-12 12:00:00+00:00",
            "auth_version": 2,
        }
        with self.client.session_transaction() as browser_session:
            browser_session["user_id"] = 88
            browser_session["auth_version"] = 1
            browser_session["csrf_token"] = "old-csrf-token"

        with patch.object(server, "connect", return_value=FakeSessionConnection(user)), patch.object(
            server, "log_siem_event"
        ):
            response = self.client.get("/api/state")

        self.assertEqual(response.status_code, 401)
        with self.client.session_transaction() as browser_session:
            self.assertEqual(dict(browser_session), {})

    def test_demo_migration_revokes_credentials_and_admin_role_once(self):
        connection = FakeMigrationConnection()
        with patch.object(server, "log_siem_event"):
            server.migrate_demo_accounts(connection)

        updates = [params for query, params in connection.calls if query.startswith("UPDATE users")]
        self.assertEqual(len(updates), 3)
        self.assertTrue(
            all(
                len(password_hash.split("$")) == 3
                and password_hash.split("$")[0] == str(server.PASSWORD_ITERATIONS)
                and len(password_hash.split("$")[1]) == 32
                and len(password_hash.split("$")[2]) == 64
                for password_hash, _username, _email in updates
            )
        )
        self.assertTrue(
            any(
                "role = CASE WHEN role = 'SUPERADMIN' THEN 'TRADER'" in query
                and "auth_version = auth_version + 1" in query
                for query, _ in connection.calls
            )
        )
        self.assertTrue(any(query.startswith("INSERT INTO app_migrations") for query, _ in connection.calls))

    def test_frontend_assets_are_served(self):
        for filename in ("app.js", "styles.css", "tailwind.css"):
            with self.subTest(filename=filename):
                response = self.client.get(f"/assets/{filename}")
                self.assertEqual(response.status_code, 200)
                response.close()

    def test_demo_passwords_are_hashed_and_verified(self):
        password_hash = server.hash_password("example-password")
        self.assertNotEqual(password_hash, "example-password")
        self.assertTrue(server.verify_password("example-password", password_hash))
        self.assertFalse(server.verify_password("wrong-password", password_hash))

    def test_trade_validation_rejects_unknown_pair(self):
        with self.assertRaises(ValueError):
            server.validate_trade(
                {"pair": "BTC/EUR", "side": "BUY", "amount": 1, "price": 1}
            )

    def test_trade_validation_rejects_non_finite_amount(self):
        with self.assertRaises(ValueError):
            server.validate_trade(
                {"pair": "ETH/EUR", "side": "BUY", "amount": float("inf"), "price": 1}
            )

    def test_demo_trade_updates_fake_wallet_and_records_transaction(self):
        connection = FakeTradeConnection()
        user = {"id": 7, "username": "demo", "role": "TRADER"}
        with patch.object(server, "log_siem_event"):
            server.execute_demo_trade(
                connection,
                user,
                {"pair": "ETH/EUR", "side": "BUY", "amount": 2, "price": 0.01},
            )

        updates = [params for query, params in connection.calls if query.startswith("UPDATE wallets")]
        self.assertEqual(len(updates), 1)
        self.assertAlmostEqual(updates[0][0], 979.98)  # 1000 - 20 - 0,1 % de frais
        self.assertEqual(json.loads(updates[0][1]), {"eth": 3.0})
        transaction = next(
            params for query, params in connection.calls
            if query.startswith("INSERT INTO transactions")
        )
        self.assertEqual(transaction[4], 10.0)
        self.assertGreater(connection.current_price, 10.0)
        self.assertTrue(
            any("INSERT INTO market_price_history" in query for query, _ in connection.calls)
        )
        self.assertTrue(any("INSERT INTO audit_logs" in query for query, _ in connection.calls))

    def test_demo_sale_lowers_the_shared_market_price(self):
        connection = FakeTradeConnection()
        user = {"id": 7, "username": "demo", "role": "TRADER"}
        with patch.object(server, "log_siem_event"):
            server.execute_demo_trade(
                connection,
                user,
                {"pair": "ETH/EUR", "side": "SELL", "amount": 0.5},
            )

        updates = [params for query, params in connection.calls if query.startswith("UPDATE wallets")]
        self.assertAlmostEqual(updates[0][0], 1004.995)  # 1000 + 5 - 0,1 % de frais
        self.assertEqual(json.loads(updates[0][1]), {"eth": 0.5})
        self.assertLess(connection.current_price, 10.0)

    def test_market_tick_adds_a_shared_random_price_sample(self):
        connection = FakeTradeConnection(
            last_tick_at=datetime.now(timezone.utc) - timedelta(seconds=10)
        )
        with (
            patch.object(server.random, "uniform", return_value=0.001),
            patch.object(server.random, "random", return_value=0.5),
        ):
            updated = server.advance_market(connection)

        self.assertTrue(updated)
        self.assertGreater(connection.current_price, 10.0)
        self.assertTrue(
            any("INSERT INTO market_price_history" in query for query, _ in connection.calls)
        )

    def test_registration_creates_a_session_and_demo_wallet(self):
        connection = FakeRegistrationConnection()
        with (
            patch.object(server, "connect", side_effect=[connection, connection]),
            patch.object(server, "log_siem_event"),
            patch.object(server, "record_audit"),
            patch.object(
                server.app,
                "config",
                {**server.app.config, "SESSION_COOKIE_SECURE": True},
            ),
        ):
            response = self.client.post(
                "/api/register",
                json={
                    "username": "carol",
                    "email": "carol@example.org",
                    "password": "a-strong-demo-password",
                },
            )

        self.assertEqual(response.status_code, 201, response.get_json())
        self.assertEqual(response.json["user"]["username"], "carol")
        wallet = response.json["state"]["wallets"][0]
        self.assertEqual(wallet["balance_eur"], 10000.0)
        self.assertNotIn("balance_usdt", wallet)
        self.assertNotIn("balance_usd", wallet)
        self.assertEqual(response.json["state"]["base_currency"], "EUR")
        self.assertEqual(response.json["state"]["fiat_rates"]["EUR"], 1.0)
        self.assertEqual(response.json["state"]["fiat_rates"]["USD"], 1.08)
        self.assertEqual(len(response.json["state"]["market"]["assets"]), len(server.ASSET_PRICES))
        self.assertTrue(response.json["state"]["csrf_token"])
        self.assertNotIn("auth_version", response.json["user"])
        self.assertNotIn("auth_version", response.json["state"]["current_user"])
        with self.client.session_transaction() as browser_session:
            self.assertEqual(browser_session["auth_version"], 1)
        self.assertIn("Secure", response.headers["Set-Cookie"])

    def test_audit_api_denies_non_admin_users(self):
        user = {"id": 11, "username": "carol", "role": "TRADER"}
        with self.client.session_transaction() as browser_session:
            browser_session["user_id"] = user["id"]
            browser_session["csrf_token"] = "test-csrf-token"
        with (
            patch.object(server, "get_user", return_value=user),
            patch.object(server, "log_siem_event"),
            patch.object(server, "record_audit"),
        ):
            response = self.client.post(
                "/api/audit",
                json={"event": "TEST", "details": "test"},
                headers={"X-CSRF-Token": "test-csrf-token"},
            )

        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json["error"], "Accès réservé à l’administration.")

    def test_market_api_returns_shared_quotes_without_user_data(self):
        user = {"id": 11, "username": "carol", "role": "TRADER"}
        with (
            patch.object(server, "require_user", return_value=(user, None)),
            patch.object(server, "connect", return_value=FakeRegistrationConnection()),
        ):
            response = self.client.get("/api/market")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.json["market"]["assets"]), len(server.ASSET_PRICES))
        self.assertNotIn("user_id", response.json["market"]["assets"][0])

    def test_legacy_password_hashes_still_verify_and_are_flagged_for_rehash(self):
        import hashlib

        salt = bytes(range(16))
        digest = hashlib.pbkdf2_hmac("sha256", b"old-password-1234", salt, 260_000)
        legacy = f"{salt.hex()}${digest.hex()}"
        self.assertTrue(server.verify_password("old-password-1234", legacy))
        self.assertTrue(server.password_needs_rehash(legacy))
        self.assertFalse(server.password_needs_rehash(server.hash_password("x" * 20)))

    def test_new_password_policy_rejects_predictable_passwords(self):
        with self.assertRaises(ValueError):
            server.validate_new_password("aaaaaaaaaaaaaaaa")
        with self.assertRaises(ValueError):
            server.validate_new_password("motdepasse123")
        with self.assertRaises(ValueError):
            server.validate_new_password("carol-is-great-1", "carol")
        server.validate_new_password("une phrase de passe originale", "carol")

    def test_trade_round_trip_cannot_create_money(self):
        # Frais aller-retour (0,2 %) > impact de prix maximal (0,1 %).
        self.assertGreater(2 * server.TRADE_FEE_RATE, server.MAX_PRICE_IMPACT)

    def test_trade_rejects_dust_amounts(self):
        with self.assertRaises(ValueError):
            server.validate_trade({"pair": "ETH/EUR", "side": "BUY", "amount": 1e-12})

    def test_trade_note_control_characters_are_removed(self):
        *_, note = server.validate_trade(
            {"pair": "ETH/EUR", "side": "BUY", "amount": 1, "note": "a\nb\x00c"}
        )
        self.assertEqual(note, "a b c")

    def test_rate_limit_is_scoped_to_identity_and_ip(self):
        with server.app.test_request_context("/", environ_base={"REMOTE_ADDR": "10.0.0.1"}):
            # Beaucoup d'échecs globaux sur le pseudo, mais pas depuis cette IP.
            connection = FakeRateLimitConnection(identity_failures=0, ip_failures=0)
            self.assertFalse(server.auth_rate_limit(connection, "login", "admin", 10, 30, 15))

    def test_mutation_rate_limit_blocks_bursts(self):
        server._mutation_hits.clear()
        results = [server.mutation_rate_limited(9999) for _ in range(server.MUTATION_LIMIT + 1)]
        self.assertFalse(any(results[:-1]))
        self.assertTrue(results[-1])
        server._mutation_hits.clear()

    def test_audit_api_rejects_spoofed_server_events(self):
        admin = {"id": 1, "username": "root", "role": "SUPERADMIN"}
        with self.client.session_transaction() as browser_session:
            browser_session["user_id"] = admin["id"]
            browser_session["csrf_token"] = "test-csrf-token"
        with (
            patch.object(server, "get_user", return_value=admin),
            patch.object(server, "log_siem_event"),
            patch.object(server, "record_audit"),
        ):
            response = self.client.post(
                "/api/audit",
                json={"event": "login success!", "details": "x"},
                headers={"X-CSRF-Token": "test-csrf-token"},
            )
        self.assertEqual(response.status_code, 400)

    def test_csp_is_strict_and_hsts_is_sent_when_cookies_are_secure(self):
        response = self.client.get("/")
        csp = response.headers["Content-Security-Policy"]
        self.assertNotIn("'unsafe-inline'", csp)
        self.assertIn("chart.umd.min.js", csp)
        self.assertEqual(response.headers["Cross-Origin-Opener-Policy"], "same-origin")
        if server.app.config["SESSION_COOKIE_SECURE"]:
            self.assertIn("Strict-Transport-Security", response.headers)

    def test_wallet_and_idor_policy(self):
        trader = {"id": 5, "role": "TRADER"}
        admin = {"id": 1, "role": "SUPERADMIN"}
        self.assertTrue(server.can_read_wallet(trader, 5))
        self.assertFalse(server.can_read_wallet(trader, 6))
        self.assertTrue(server.can_read_wallet(admin, 6))

    def test_idor_check_is_reserved_to_admins(self):
        trader = {"id": 5, "username": "bob", "role": "TRADER"}
        with self.client.session_transaction() as browser_session:
            browser_session["user_id"] = trader["id"]
            browser_session["csrf_token"] = "test-csrf-token"
        with patch.object(server, "get_user", return_value=trader), patch.object(
            server, "log_siem_event"
        ):
            response = self.client.post(
                "/api/admin/idor-check",
                json={"requester_id": 5, "target_id": 6},
                headers={"X-CSRF-Token": "test-csrf-token"},
            )
        self.assertEqual(response.status_code, 403)

    def test_wallet_endpoint_blocks_other_users(self):
        trader = {"id": 5, "username": "bob", "role": "TRADER"}
        with patch.object(server, "require_user", return_value=(trader, None)), patch.object(
            server, "log_siem_event"
        ), patch.object(server, "record_audit"):
            response = self.client.get("/api/wallet/6")
        self.assertEqual(response.status_code, 403)

    def test_realtime_endpoints_require_authentication(self):
        for path in ("/api/stream", "/api/market", "/api/market/candles?symbol=ETH&tf=1m"):
            with patch.object(server, "log_siem_event"):
                self.assertEqual(self.client.get(path).status_code, 401, path)

    def test_candles_reject_unknown_symbol_or_timeframe(self):
        user = {"id": 5, "username": "bob", "role": "TRADER"}
        with patch.object(server, "require_user", return_value=(user, None)):
            self.assertEqual(self.client.get("/api/market/candles?symbol=BTC&tf=1m").status_code, 400)
            self.assertEqual(self.client.get("/api/market/candles?symbol=ETH&tf=9d").status_code, 400)

    def test_stream_limit_per_user(self):
        server._stream_counts.clear()
        for _ in range(server.STREAM_MAX_PER_USER):
            self.assertTrue(server.acquire_stream(42))
        self.assertFalse(server.acquire_stream(42))
        server.release_stream(42)
        self.assertTrue(server.acquire_stream(42))
        server._stream_counts.clear()

    def test_sse_message_format(self):
        message = server.sse_message("market", {"a": 1})
        self.assertEqual(message, 'event: market\ndata: {"a":1}\n\n')

    def test_trade_pairs_are_quoted_in_euro(self):
        pair, asset, *_ = server.validate_trade({"pair": "eth/eur", "side": "BUY", "amount": 1})
        self.assertEqual((pair, asset), ("ETH/EUR", "eth"))
        with self.assertRaises(ValueError):
            server.validate_trade({"pair": "ETH/USDT", "side": "BUY", "amount": 1})

    def test_euro_migration_folds_legacy_balances_once(self):
        connection = FakeMigrationConnection()
        server.migrate_wallets_to_eur(connection)
        queries = [query for query, _ in connection.calls]
        self.assertTrue(any("balance_eur = balance_eur + balance_usdt + balance_usd" in q for q in queries))
        self.assertTrue(any(q.startswith("INSERT INTO app_migrations") for q in queries))

    def test_lab_vm_can_serve_plain_http_by_ip_only_when_explicitly_allowed(self):
        env = {"FLASK_SECRET_KEY": "a" * 64, "HOST": "0.0.0.0", "COOKIE_SECURE": "0"}
        insecure_config = {**server.app.config, "SESSION_COOKIE_SECURE": False}
        with patch.dict("os.environ", env), patch.object(server, "APP_ENV", "production"), patch.object(
            server.app, "config", insecure_config
        ):
            with patch.object(server, "INSECURE_LAB_HTTP", False):
                with self.assertRaisesRegex(RuntimeError, "ALLOW_INSECURE_HTTP"):
                    server.validate_configuration()
            with patch.object(server, "INSECURE_LAB_HTTP", True):
                server.validate_configuration()

    def test_fees_are_proportional_to_the_amount(self):
        user = {"id": 7, "username": "demo", "role": "TRADER"}
        fees = []
        for amount in (0.1, 0.4):
            connection = FakeTradeConnection()
            with patch.object(server, "log_siem_event"):
                server.execute_demo_trade(
                    connection, user, {"pair": "ETH/EUR", "side": "BUY", "amount": amount}
                )
            transaction = next(
                params for query, params in connection.calls
                if query.startswith("INSERT INTO transactions")
            )
            total, fee = transaction[5], transaction[7]
            self.assertAlmostEqual(fee, total * server.TRADE_FEE_RATE)
            fees.append(fee)
        self.assertAlmostEqual(fees[1] / fees[0], 4.0)

    def test_backfill_builds_a_week_of_history_when_it_is_missing(self):
        class Cursor:
            def __init__(self):
                self.batches = []

            def __enter__(self):
                return self

            def __exit__(self, *_exc):
                return False

            def executemany(self, query, rows):
                self.batches.append((query, list(rows)))

        class Connection:
            def __init__(self):
                self.cursor_obj = Cursor()
                self.first = datetime.now(timezone.utc)

            def execute(self, query, params=()):
                query = query.strip()
                if query.startswith("SELECT symbol FROM cryptos"):
                    return FakeCursor(rows=[{"symbol": "ETH"}])
                if "COUNT(*) AS n" in query:
                    return FakeCursor({"n": 1, "first": self.first})
                if query.startswith("SELECT price FROM market_price_history"):
                    return FakeCursor({"price": 3500.0})
                raise AssertionError(query)

            def cursor(self):
                return self.cursor_obj

        connection = Connection()
        server.backfill_market_history(connection)
        (_query, rows), = connection.cursor_obj.batches
        self.assertGreater(len(rows), 10_000)
        prices = [price for _symbol, price, _moment in rows]
        self.assertTrue(all(2100 <= price <= 5600 for price in prices))
        oldest = min(moment for _symbol, _price, moment in rows)
        self.assertGreater((connection.first - oldest).days, 5)

    def test_backfill_skips_assets_that_already_have_history(self):
        class Connection:
            def execute(self, query, params=()):
                if query.strip().startswith("SELECT symbol FROM cryptos"):
                    return FakeCursor(rows=[{"symbol": "ETH"}])
                return FakeCursor({"n": 5000, "first": datetime.now(timezone.utc)})

            def cursor(self):
                raise AssertionError("aucune insertion attendue")

        server.backfill_market_history(Connection())


class FakeAccountConnection:
    def __init__(self, password="ancien-mot-de-passe-1"):
        self.calls = []
        self.password_hash = server.hash_password(password)

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False

    def execute(self, query, params=()):
        query = " ".join(query.split())
        self.calls.append((query, params))
        if "COUNT(*) FILTER" in query:
            return FakeCursor({"identity_failures": 0, "ip_failures": 0, "identity_global_failures": 0})
        if query.startswith("SELECT password_hash FROM users"):
            return FakeCursor({"password_hash": self.password_hash})
        if query.startswith("UPDATE users SET password_hash"):
            return FakeCursor({"auth_version": 2})
        if query.startswith("SELECT EXTRACT(EPOCH"):
            return FakeCursor({"version": 1234})
        return FakeCursor()


class AccountTests(unittest.TestCase):
    USER = {"id": 5, "username": "bob", "email": "bob@example.org", "role": "TRADER"}
    PNG = bytes([0x89]) + b"PNG" + bytes([0x0D, 0x0A, 0x1A, 0x0A]) + b"0" * 64

    def setUp(self):
        server.app.config.update(TESTING=True)
        server.app.secret_key = "test-only-secret-key-not-for-deployments"
        server._mutation_hits.clear()
        self.client = server.app.test_client()
        with self.client.session_transaction() as browser_session:
            browser_session["user_id"] = self.USER["id"]
            browser_session["auth_version"] = 1
            browser_session["csrf_token"] = "csrf-ok"
        self.headers = {"X-CSRF-Token": "csrf-ok"}

    def patches(self, connection=None):
        stack = [
            patch.object(server, "require_user", return_value=(self.USER, None)),
            patch.object(server, "log_siem_event"),
            patch.object(server, "record_audit"),
        ]
        if connection is not None:
            stack.append(patch.object(server, "connect", return_value=connection))
        return stack

    def post(self, path, **kwargs):
        from contextlib import ExitStack

        connection = kwargs.pop("connection", None)
        with ExitStack() as stack:
            for context in self.patches(connection):
                stack.enter_context(context)
            return self.client.post(path, headers=self.headers, **kwargs)

    def test_image_type_is_detected_from_the_bytes(self):
        self.assertEqual(server.detect_image_type(self.PNG), "image/png")
        self.assertEqual(server.detect_image_type(bytes([0xFF, 0xD8, 0xFF, 0xE0]) + b"abc"), "image/jpeg")
        self.assertEqual(server.detect_image_type(b"RIFF" + bytes(4) + b"WEBPVP8 "), "image/webp")
        self.assertIsNone(server.detect_image_type(b"<svg onload=alert(1)>"))
        self.assertIsNone(server.detect_image_type(b"GIF89a"))

    def test_avatar_upload_rejects_non_images_even_with_an_image_header(self):
        response = self.post("/api/account/avatar", data=b"<svg onload=alert(1)>", content_type="image/png")
        self.assertEqual(response.status_code, 400)

    def test_avatar_upload_rejects_oversized_images(self):
        big = self.PNG + b"0" * server.AVATAR_MAX_BYTES
        response = self.post("/api/account/avatar", data=big, content_type="image/png")
        self.assertEqual(response.status_code, 400)

    def test_avatar_upload_requires_the_csrf_token(self):
        with patch.object(server, "require_user", return_value=(self.USER, None)), patch.object(
            server, "log_siem_event"
        ), patch.object(server, "record_audit"):
            response = self.client.post("/api/account/avatar", data=self.PNG, content_type="image/png")
        self.assertEqual(response.status_code, 403)

    def test_avatar_upload_stores_a_valid_image(self):
        connection = FakeAccountConnection()
        response = self.post("/api/account/avatar", data=self.PNG, content_type="image/png", connection=connection)
        self.assertEqual(response.status_code, 200, response.get_json())
        self.assertEqual(response.json["avatar_version"], 1234)
        insert = next(params for query, params in connection.calls if "INSERT INTO user_avatars" in query)
        self.assertEqual(insert[:2], (5, "image/png"))

    def test_password_change_rejects_a_wrong_current_password(self):
        response = self.post(
            "/api/account/password",
            json={"current_password": "pas-le-bon-mot-de-passe", "new_password": "un-nouveau-mot-de-passe-9"},
            connection=FakeAccountConnection(),
        )
        self.assertEqual(response.status_code, 403)

    def test_password_change_rejects_weak_new_passwords(self):
        response = self.post(
            "/api/account/password",
            json={"current_password": "ancien-mot-de-passe-1", "new_password": "aaaaaaaaaaaaaaaa"},
            connection=FakeAccountConnection(),
        )
        self.assertEqual(response.status_code, 400)

    def test_password_change_revokes_other_sessions_but_keeps_this_one(self):
        connection = FakeAccountConnection()
        response = self.post(
            "/api/account/password",
            json={"current_password": "ancien-mot-de-passe-1", "new_password": "un-nouveau-mot-de-passe-9"},
            connection=connection,
        )
        self.assertEqual(response.status_code, 200, response.get_json())
        update = next(q for q, _ in connection.calls if q.startswith("UPDATE users SET password_hash"))
        self.assertIn("auth_version = auth_version + 1", update)
        with self.client.session_transaction() as browser_session:
            self.assertEqual(browser_session["auth_version"], 2)

    def test_email_change_needs_the_current_password_and_a_valid_address(self):
        wrong = self.post(
            "/api/account/email",
            json={"email": "nouveau@example.org", "password": "mauvais"},
            connection=FakeAccountConnection(),
        )
        self.assertEqual(wrong.status_code, 403)
        invalid = self.post(
            "/api/account/email",
            json={"email": "pas-un-email", "password": "ancien-mot-de-passe-1"},
            connection=FakeAccountConnection(),
        )
        self.assertEqual(invalid.status_code, 400)
        ok = self.post(
            "/api/account/email",
            json={"email": "Nouveau@Example.org", "password": "ancien-mot-de-passe-1"},
            connection=FakeAccountConnection(),
        )
        self.assertEqual(ok.status_code, 200)
        self.assertEqual(ok.json["email"], "nouveau@example.org")

    def test_account_endpoints_require_authentication(self):
        anonymous = server.app.test_client()
        with patch.object(server, "log_siem_event"):
            self.assertEqual(anonymous.get("/api/account/avatar").status_code, 401)

    def test_logo_is_served_and_the_page_uses_it(self):
        self.assertEqual(self.client.get("/assets/logo.svg").status_code, 200)
        page = self.client.get("/").data
        self.assertIn(b"logo.svg", page)
        self.assertNotIn(b'id="live-status"', page)
        self.assertIn(b'id="tab-account"', page)


if __name__ == "__main__":
    unittest.main()
