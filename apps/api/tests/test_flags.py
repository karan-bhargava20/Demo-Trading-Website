from app.flags import effective_flags
from app.main import load_flags


def test_local_references_fail_closed_outside_local() -> None:
    records = {
        "voice": (True, "LOCAL-DEV-TEST-01"),
        "minors": (True, "LOCAL-DEV-TEST-02"),
        "public_ai": (True, "LOCAL-DEV-TEST-03"),
    }
    assert all(effective_flags("local", records).values())
    for environment in ("staging", "production"):
        assert effective_flags(environment, records) == {
            "voice": False,
            "minors": False,
            "public_ai": False,
        }


def test_missing_references_fail_closed() -> None:
    records = {"voice": (True, None), "minors": (True, ""), "public_ai": (True, "  ")}
    assert not any(effective_flags("staging", records).values())


def test_environment_kill_switches_override_signed_flags(monkeypatch) -> None:
    monkeypatch.setenv("APP_ENV", "staging")
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setattr(
        "app.main.effective_flags", lambda *_: {"voice": True, "minors": True, "public_ai": True},
    )
    monkeypatch.setenv("VOICE_ENABLED", "false")
    monkeypatch.setenv("AI_AGENT_ENABLED", "false")
    monkeypatch.setenv("MINORS_ENABLED", "false")
    assert load_flags() == {"voice": False, "minors": False, "public_ai": False}
