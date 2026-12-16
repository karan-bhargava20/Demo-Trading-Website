"""Phase 1A integration checks against a disposable local PostgreSQL database."""

import os
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from time import time
from types import SimpleNamespace
from uuid import UUID, uuid4

import jwt
import psycopg
import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo
from psycopg.errors import CheckViolation, InsufficientPrivilege

from app.accounts import DISCLAIMER_VERSION
from app.authentication import COOKIE, InvalidSession, access_ids, mint_access
from app.main import app
from app.support import limiter

ORIGIN = "https://riskfree-desk.pages.dev"
HEADERS = {"Origin": ORIGIN}
SECRET = "local-phase1a-test-signing-key" * 2
TEST_ROLE_PASSWORD = "phase1a-fixture-role"


def test_access_tokens_verify_signature_and_reject_other_secret() -> None:
    user_id, session_id = uuid4(), uuid4()
    token = mint_access(user_id, session_id, SECRET)
    assert access_ids(token, SECRET) == (user_id, session_id)
    with pytest.raises(InvalidSession):
        access_ids(token, SECRET[::-1])


def test_google_sign_in_rate_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ALLOWED_ORIGINS", ORIGIN)
    monkeypatch.setenv("JWT_SECRET", SECRET)
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "fixture-client")
    monkeypatch.setattr("app.authentication.verify_google_claims", lambda *_: ("GOOGLE_TOKEN_INVALID", {}))
    client = TestClient(app)
    limiter.reset()
    try:
        for _ in range(10):
            assert client.post("/api/auth/google", headers=HEADERS, json={"credential": "fixture"}).status_code == 401
        rejected = client.post("/api/auth/google", headers=HEADERS, json={"credential": "fixture"})
        assert rejected.status_code == 429
        assert rejected.json() == {"detail": "Too many requests"}
    finally:
        limiter.reset()


@pytest.fixture(scope="module")
def database() -> Iterator[str]:
    owner = os.getenv("TEST_POSTGRES_URL")
    if not owner:
        pytest.skip("Set TEST_POSTGRES_URL to a disposable local Phase 1A database")
    info = conninfo_to_dict(owner)
    assert info.get("host") in {"127.0.0.1", "localhost", "::1"}
    assert info.get("dbname") in {"phase1a_test", "phase1c_test", "phase1d_test"}
    with psycopg.connect(owner) as connection:
        for role in ("app_server_ops", "app_user_ops"):
            if not connection.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (role,)).fetchone():
                connection.execute(sql.SQL("CREATE ROLE {} LOGIN PASSWORD {}").format(
                    sql.Identifier(role), sql.Literal(TEST_ROLE_PASSWORD),
                ))
    with pytest.MonkeyPatch.context() as env:
        env.setenv("DATABASE_URL_DIRECT", owner)
        command.upgrade(Config("alembic.ini"), "head")
    yield owner


@pytest.fixture
def configured(database: str, monkeypatch: pytest.MonkeyPatch) -> str:
    limiter.reset()
    monkeypatch.setenv("ALLOWED_ORIGINS", ORIGIN)
    monkeypatch.setenv("JWT_SECRET", SECRET)
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "fixture-client")
    monkeypatch.setenv("DATABASE_URL", make_conninfo(
        database, user="app_server_ops", password=TEST_ROLE_PASSWORD,
    ))
    monkeypatch.setenv("DATABASE_URL_USER_OPS", make_conninfo(
        database, user="app_user_ops", password=TEST_ROLE_PASSWORD,
    ))

    def fake_google(credential: str, audience: str) -> tuple[str, dict[str, object]]:
        claims = jwt.decode(
            credential, SECRET, algorithms=["HS256"], audience=audience, options={"require": ["sub", "aud"]},
        )
        return "verified", claims

    monkeypatch.setattr("app.authentication.verify_google_claims", fake_google)
    return database


def google_fixture(subject: str, device: str = "device", email: str = "fixture@example.test") -> str:
    return jwt.encode(
        {"sub": subject, "aud": "fixture-client", "jti": device, "email": email,
         "name": "Test User"}, SECRET, algorithm="HS256",
    )


def login(client: TestClient, subject: str, device: str = "device", email: str = "fixture@example.test") -> dict:
    response = client.post(
        "/api/auth/google", headers=HEADERS, json={"credential": google_fixture(subject, device, email)},
    )
    assert response.status_code == 200, response.text
    return response.json()


def signed_in(session: dict) -> dict[str, str]:
    return HEADERS | {"Authorization": f"Bearer {session['access_token']}"}


def test_access_tokens_reject_invalid_claims_and_mismatched_session(configured: str) -> None:
    client = TestClient(app)
    original = login(client, str(uuid4()))
    other = login(client, str(uuid4()))
    claims = jwt.decode(original["access_token"], SECRET, algorithms=["HS256"], options={"verify_aud": False})
    expired_at = int(time()) - 60
    invalid_tokens = (
        jwt.encode(claims, "", algorithm="none"),
        jwt.encode(claims, SECRET[::-1], algorithm="HS256"),
        jwt.encode(claims | {"iat": expired_at - 60, "exp": expired_at}, SECRET, algorithm="HS256"),
        jwt.encode(claims | {"sub": other["user"]["user_id"]}, SECRET, algorithm="HS256"),
    )
    for token in invalid_tokens:
        response = client.get("/api/me", headers=HEADERS | {"Authorization": f"Bearer {token}"})
        assert response.status_code == 401
        assert response.json() == {"detail": "AUTH_REQUIRED"}

    assert client.get("/api/me", headers=signed_in(original)).status_code == 200
    assert client.get("/api/me", headers=signed_in(other)).status_code == 200


def test_chart_usage_write_uses_authenticated_scope(configured: str) -> None:
    client = TestClient(app)
    session = login(client, str(uuid4()))
    headers = signed_in(session)
    response = client.post("/api/usage/chart", headers=headers, json={"event": "drawing_used", "value": "rr"})
    assert response.status_code == 204
    assert client.post("/api/usage/chart", headers=headers,
                       json={"event": "drawing_used", "value": "private data"}).status_code == 422
    with psycopg.connect(configured) as connection:
        assert connection.execute(
            "SELECT event, meta FROM public.usage_events WHERE user_id = %s AND feature_key = 'chart'",
            (session["user"]["user_id"],),
        ).fetchall() == [("drawing_used", {"value": "rr"})]
        assert connection.execute(
            "SELECT has_function_privilege('app_user_ops', 'public.fn_chart_usage(uuid,text,text)', 'EXECUTE')",
        ).fetchone() == (False,)


@pytest.mark.parametrize(("count", "same_token"), [(2, True), (2, False), (20, False)])
def test_login_race_provisions_only_one_wallet(configured: str, count: int, same_token: bool) -> None:
    for _ in range(int(os.getenv("TEST_LOGIN_RACE_ROUNDS", "1"))):
        limiter.reset()
        run_login_race(configured, count, same_token)


def run_login_race(configured: str, count: int, same_token: bool, subject: str | None = None) -> None:
    subject = subject or str(uuid4())
    ready = Barrier(count)

    def attempt(index: int) -> dict:
        client = TestClient(app, client=(f"192.0.2.{index + 1}", 9999))
        ready.wait(timeout=30)
        return login(client, subject, "same" if same_token else str(index))["user"]

    with ThreadPoolExecutor(max_workers=count) as threads:
        results = list(threads.map(attempt, range(count)))
    user_id = results[0]["user_id"]
    assert {result["user_id"] for result in results} == {user_id}
    assert {result["wallet_id"] for result in results} == {results[0]["wallet_id"]}
    assert {result["cash_paise"] for result in results} == {50_000_000}
    with psycopg.connect(configured) as connection:
        row = connection.execute(
            """SELECT
               (SELECT count(*) FROM public.users WHERE google_sub = %s),
               (SELECT count(*) FROM public.profiles WHERE user_id = %s),
               (SELECT count(*) FROM public.wallets WHERE user_id = %s AND status = 'active'),
               (SELECT count(*) FROM public.ledger l JOIN public.wallets w ON w.id = l.wallet_id
                WHERE w.user_id = %s AND l.ref_type = 'initial_credit')""",
            (subject, user_id, user_id, user_id),
        ).fetchone()
    assert row == (1, 1, 1, 1)


def test_concurrent_login_refresh_and_disclaimer_keep_the_same_wallet(configured: str) -> None:
    subject = str(uuid4())
    client = TestClient(app, base_url="https://testserver")
    session = login(client, subject)
    cookie = client.cookies.get(COOKIE)
    ready = Barrier(3)

    def request(index: int) -> dict:
        with TestClient(app, base_url="https://testserver", client=(f"192.0.2.{index + 1}", 9999)) as device:
            ready.wait(timeout=5)
            if index == 0:
                return login(device, subject)["user"]
            if index == 1:
                result = device.post("/api/auth/refresh", headers=HEADERS | {"Cookie": f"{COOKIE}={cookie}"})
                assert result.status_code == 200
                return result.json()["user"]
            result = device.post("/api/onboarding/disclaimer", headers=signed_in(session),
                                 json={"version": DISCLAIMER_VERSION})
            assert result.status_code == 200
            return result.json()

    with ThreadPoolExecutor(max_workers=3) as executor:
        responses = list(executor.map(request, range(3)))
    assert {result["user_id"] for result in responses} == {session["user"]["user_id"]}
    assert {result["wallet_id"] for result in responses} == {session["user"]["wallet_id"]}
    assert {result["cash_paise"] for result in responses} == {50_000_000}
    assert client.get("/api/me", headers=signed_in(session)).json()["onboarding_step"] == 2


def test_onboarding_resumes_across_devices_and_rejects_protected_fields(configured: str) -> None:
    subject = str(uuid4())
    client = TestClient(app, base_url="https://testserver")
    session = login(client, subject)
    headers = signed_in(session)
    assert session["user"]["onboarding_step"] == 1
    assert client.post(
        "/api/onboarding/answers", headers=headers,
        json={"age_bracket": "18_24", "experience": "new", "language": "hi"},
    ).status_code == 409
    assert client.post(
        "/api/onboarding/disclaimer", headers=headers, json={"version": DISCLAIMER_VERSION},
    ).json()["onboarding_step"] == 2
    second = TestClient(app, base_url="https://testserver")
    second_session = login(second, subject, "second-device")
    headers = signed_in(second_session)
    assert second_session["user"]["onboarding_step"] == 2
    assert second.post(
        "/api/onboarding/answers", headers=headers,
        json={"age_bracket": "18_24", "experience": "new", "language": "hi"},
    ).json()["onboarding_step"] == 3
    assert second.post(
        "/api/onboarding/mode", headers=headers, json={"ui_mode": "simple"},
    ).json()["onboarding_step"] == 4
    for field in ("age_group", "age_bracket", "disclaimer_ack_at", "disclaimer_version",
                  "minor_status", "wallet", "created_at", "cash_paise"):
        assert second.patch("/api/me", headers=headers, json={field: "ignored"}).status_code == 422
    assert second.patch(
        "/api/me", headers=headers, json={"display_name": "Updated Name"},
    ).json()["display_name"] == "Updated Name"
    with psycopg.connect(configured) as connection:
        connection.execute("UPDATE public.profiles SET disclaimer_version = 'old' WHERE user_id = %s",
                           (session["user"]["user_id"],))
    assert second.get("/api/me", headers=headers).json()["onboarding_step"] == 1
    assert second.post(
        "/api/onboarding/disclaimer", headers=headers, json={"version": DISCLAIMER_VERSION},
    ).json()["onboarding_step"] == 4


def test_refresh_reuse_revokes_only_its_session_family(configured: str) -> None:
    client = TestClient(app, base_url="https://testserver")
    other = TestClient(app, base_url="https://testserver")
    subject = str(uuid4())
    original = login(client, subject)
    login(other, subject, device="other-device")
    old = client.cookies.get(COOKIE)
    assert old
    assert client.post("/api/auth/refresh", headers={"Origin": "https://other.example"}).status_code == 403
    refreshed = client.post("/api/auth/refresh", headers=HEADERS)
    assert refreshed.status_code == 200
    assert client.cookies.get(COOKIE) != old
    replay = TestClient(app, base_url="https://testserver")
    assert replay.post("/api/auth/refresh", headers=HEADERS | {"Cookie": f"{COOKIE}={old}"}).status_code == 401
    assert client.get("/api/me", headers=signed_in(original)).status_code == 401
    assert client.get("/api/me", headers=signed_in(refreshed.json())).status_code == 401
    assert client.post("/api/auth/refresh", headers=HEADERS).status_code == 401
    other_refresh = other.post("/api/auth/refresh", headers=HEADERS)
    assert other_refresh.status_code == 200
    other_headers = signed_in(other_refresh.json())
    assert other.post("/api/auth/logout", headers=other_headers).status_code == 204
    assert other.get("/api/me", headers=other_headers).status_code == 401


@pytest.mark.parametrize("age", ["under_15", "15_17"])
def test_blocked_age_purges_the_account_and_wallet(configured: str, age: str) -> None:
    client = TestClient(app, base_url="https://testserver")
    session = login(client, str(uuid4()))
    headers = signed_in(session)
    assert client.post(
        "/api/onboarding/disclaimer", headers=headers, json={"version": DISCLAIMER_VERSION},
    ).status_code == 200
    response = client.post(
        "/api/onboarding/answers", headers=headers,
        json={"age_bracket": age, "experience": "new", "language": "en"},
    )
    assert response.status_code == 403 and response.json() == {"detail": "MINORS_DISABLED"}
    assert client.get("/api/me", headers=headers).status_code == 401
    with psycopg.connect(configured) as connection:
        for table, column in (("users", "id"), ("profiles", "user_id"), ("sessions", "user_id"),
                              ("wallets", "user_id"), ("consents", "user_id"), ("usage_events", "user_id")):
            assert connection.execute(
                sql.SQL("SELECT count(*) FROM public.{} WHERE {} = %s").format(
                    sql.Identifier(table), sql.Identifier(column),
                ),
                (session["user"]["user_id"],),
            ).fetchone() == (0,)
        assert connection.execute(
            "SELECT count(*) FROM public.ledger WHERE wallet_id = %s", (session["user"]["wallet_id"],),
        ).fetchone() == (0,)


def test_user_role_cannot_change_sensitive_fields_or_see_other_users(configured: str) -> None:
    first = login(TestClient(app), str(uuid4()))["user"]
    second = login(TestClient(app), str(uuid4()))["user"]
    tables = {
        "users": "id", "profiles": "user_id", "sessions": "user_id", "consents": "user_id",
        "parental_consents": "user_id", "wallets": "user_id", "notifications": "user_id",
        "usage_events": "user_id", "usage_counters": "user_id", "feature_usage": "user_id",
        "ledger": "wallet_id",
    }
    with psycopg.connect(configured) as connection:
        for account in (first, second):
            user_id = account["user_id"]
            connection.execute("INSERT INTO public.consents VALUES (%s, 'disclaimer', 'fixture', now())", (user_id,))
            connection.execute(
                "INSERT INTO public.parental_consents (user_id, parent_email_hash, status)"
                " VALUES (%s, 'fixture-hash', 'pending')", (user_id,),
            )
            connection.execute(
                "INSERT INTO public.notifications (user_id, type, payload) VALUES (%s, 'fixture', '{}')", (user_id,),
            )
            connection.execute("INSERT INTO public.usage_counters VALUES (%s, current_date, 'fixture', 1)", (user_id,))
            connection.execute("INSERT INTO public.feature_usage VALUES (%s, 'fixture', now(), now(), 1)", (user_id,))
    url = os.environ["DATABASE_URL_USER_OPS"]
    with psycopg.connect(url) as connection:
        connection.execute("SELECT set_config('app.user_id', %s, true)", (first["user_id"],))
        for table, column in tables.items():
            identity = "wallet_id" if table == "ledger" else "user_id"
            query = sql.SQL("SELECT {column} FROM public.{table} WHERE {column} IN (%s, %s)").format(
                column=sql.Identifier(column), table=sql.Identifier(table),
            )
            rows = connection.execute(query, (first[identity], second[identity])).fetchall()
            assert rows == [(UUID(first[identity]),)], table
            assert connection.execute(
                "SELECT has_table_privilege(%s, 'INSERT, UPDATE, DELETE')", (f"public.{table}",),
            ).fetchone() == (False,), table
        assert connection.execute(
            "UPDATE public.profiles SET display_name = 'cross-user' WHERE user_id = %s",
            (second["user_id"],),
        ).rowcount == 0
        assert connection.execute("SELECT wallet_id FROM public.ledger").fetchall() == [(UUID(first["wallet_id"]),)]
    with pytest.raises(InsufficientPrivilege), psycopg.connect(url) as connection:
        connection.execute("UPDATE public.profiles SET age_bracket = '55_plus'")
    with pytest.raises(InsufficientPrivilege), psycopg.connect(url) as connection:
        connection.execute("SELECT refresh_hash FROM public.sessions")


def test_guardian_email_requires_confirmation_before_simple_mode(configured: str, monkeypatch) -> None:
    flags = {"minors": True}
    monkeypatch.setattr(app.state, "feature_flags", flags, raising=False)
    monkeypatch.setenv("PARENTAL_EMAIL_API_KEY", "fixture")
    monkeypatch.setenv("PARENTAL_EMAIL_FROM", "sender@example.test")
    sent: list[str] = []
    provider_available = False

    def fake_delivery(url, **options):
        assert url == "https://api.brevo.com/v3/smtp/email"
        payload = options["json"]
        assert payload["to"] == [{"email": "guardian@example.com"}]
        if provider_available:
            link = payload["textContent"].splitlines()[-1]
            assert link.startswith(f"{ORIGIN}/guardian-consent#")
            assert "Test User" not in payload["textContent"]
            sent.append(link.split("#")[1])
        return SimpleNamespace(status_code=201 if provider_available else 503)

    monkeypatch.setattr("app.guardian.post", fake_delivery)
    client = TestClient(app, base_url="https://testserver")
    session = login(client, str(uuid4()), email="fixture@example.com")
    user_id = session["user"]["user_id"]
    headers = signed_in(session)
    assert client.post(
        "/api/onboarding/disclaimer", headers=headers, json={"version": DISCLAIMER_VERSION},
    ).status_code == 200
    pending = client.post("/api/onboarding/answers", headers=headers,
                          json={"age_bracket": "15_17", "experience": "new", "language": "hi"})
    assert pending.status_code == 200
    assert pending.json()["consent_status"] == "pending" and pending.json()["is_minor"] is True
    assert client.post("/api/onboarding/answers", headers=headers,
                       json={"age_bracket": "18_24", "experience": "new", "language": "hi"}).status_code == 403
    assert client.post("/api/onboarding/mode", headers=headers, json={"ui_mode": "simple"}).status_code == 403
    request_path = "/api/onboarding/guardian"
    confirm_path = f"{request_path}/confirm"
    assert client.post(request_path, headers=headers, json={"parent_email": "fixture@example.com"}).status_code == 422
    guardian = {"parent_email": "guardian@example.com"}
    assert client.post(request_path, headers=headers, json=guardian).status_code == 503
    with psycopg.connect(configured) as connection:
        assert connection.execute(
            "SELECT count(*) FROM public.parental_consents WHERE user_id = %s", (user_id,),
        ).fetchone() == (0,)
    provider_available = True
    assert client.post(request_path, headers=headers, json=guardian).status_code == 204
    assert client.post(request_path, headers=headers, json=guardian).status_code == 429
    with psycopg.connect(configured) as connection:
        stored = connection.execute(
            "SELECT parent_email_hash, confirmation_hash FROM public.parental_consents WHERE user_id = %s", (user_id,),
        ).fetchone()
        assert stored is not None and all(len(value) == 64 for value in stored)
        assert guardian["parent_email"] not in stored and sent[0] not in stored
        connection.execute(
            "UPDATE public.parental_consents SET confirmation_expires_at = now(),"
            " requested_at = now() - interval '1 hour' WHERE user_id = %s", (user_id,),
        )
    parent = TestClient(app)
    assert parent.post(confirm_path, headers=HEADERS, json={"token": sent[0], "approved": True}).status_code == 400
    assert client.post(request_path, headers=headers, json=guardian).status_code == 204
    confirmation = {"token": sent[1], "approved": True}
    assert parent.post(confirm_path, headers=HEADERS, json=confirmation | {"approved": False}).status_code == 422
    assert parent.post(confirm_path, headers=HEADERS, json=confirmation).status_code == 204
    assert parent.post(confirm_path, headers=HEADERS, json=confirmation).status_code == 400
    assert client.get("/api/me", headers=headers).json()["consent_status"] == "active"
    assert client.post("/api/onboarding/mode", headers=headers, json={"ui_mode": "advanced"}).status_code == 403
    assert client.patch("/api/me", headers=headers, json={"ui_mode": "advanced"}).status_code == 403
    assert client.post("/api/onboarding/mode", headers=headers, json={"ui_mode": "simple"}).json()["onboarding_step"] == 4
    flags["minors"] = False
    assert client.get("/api/me", headers=headers).status_code == 403


def test_login_failure_mid_transaction_leaves_no_orphan_user(configured: str) -> None:
    subject = str(uuid4())
    with psycopg.connect(configured) as connection:
        connection.execute("""
            CREATE FUNCTION public.test_fail_profile_insert() RETURNS trigger
            LANGUAGE plpgsql AS $$
            BEGIN RAISE EXCEPTION 'fixture inserted user but stopped before wallet'; END;
            $$;
            CREATE TRIGGER test_profile_fault BEFORE INSERT ON public.profiles
            FOR EACH ROW EXECUTE FUNCTION public.test_fail_profile_insert();
        """)
    try:
        response = TestClient(app).post(
            "/api/auth/google", headers=HEADERS, json={"credential": google_fixture(subject)},
        )
        assert response.status_code == 503
        assert "set-cookie" not in response.headers
        with psycopg.connect(configured) as connection:
            assert connection.execute(
                "SELECT count(*) FROM public.users WHERE google_sub = %s", (subject,),
            ).fetchone() == (0,)
    finally:
        with psycopg.connect(configured) as connection:
            connection.execute("""
                DROP TRIGGER test_profile_fault ON public.profiles;
                DROP FUNCTION public.test_fail_profile_insert();
            """)


def test_database_rejects_enabling_minors_without_reference(configured: str) -> None:
    with pytest.raises(CheckViolation), psycopg.connect(configured) as connection:
        connection.execute(
            "UPDATE public.feature_flags SET enabled = true, signoff_ref = NULL WHERE key = 'minors'",
        )


def test_login_checks_the_partial_unique_index_contract(configured: str) -> None:
    with psycopg.connect(configured) as connection:
        connection.execute("DROP INDEX public.wallets_one_active_per_user")
    try:
        response = TestClient(app).post(
            "/api/auth/google", headers=HEADERS, json={"credential": google_fixture(str(uuid4()))},
        )
        assert response.status_code == 503
    finally:
        with psycopg.connect(configured) as connection:
            connection.execute(
                "CREATE UNIQUE INDEX wallets_one_active_per_user "
                "ON public.wallets (user_id) WHERE status = 'active'",
            )


def test_login_takes_advisory_lock_before_commit(configured: str) -> None:
    function = 'public.fn_google_login(text,text,text,text,text,text)'
    lock = 'PERFORM pg_advisory_xact_lock(hashtext(p_sub));'
    connection = psycopg.connect(configured)

    def lock_is_held() -> bool:
        subject = str(uuid4())
        connection.execute(
            'SELECT * FROM public.fn_google_login(%s, %s, %s, NULL, %s, %s)',
            (subject, 'fixture@example.test', 'Test User', str(uuid4()), 'agent-fixture'),
        )
        with psycopg.connect(configured) as second:
            return second.execute('SELECT NOT pg_try_advisory_xact_lock(hashtext(%s))', (subject,)).fetchone() == (True,)

    try:
        definition, = connection.execute('SELECT pg_get_functiondef(%s::regprocedure)', (function,)).fetchone()
        assert lock in definition
        assert lock_is_held()
        connection.execute(definition.replace(lock, 'NULL;'))
        assert not lock_is_held()
    finally:
        connection.rollback()
        connection.close()
