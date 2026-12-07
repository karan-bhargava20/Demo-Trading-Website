from app.flags import effective_flags


def test_local_references_fail_closed_outside_local() -> None:
    records = {"voice": (True, "LOCAL-DEV-TEST-01"), "minors": (True, None)}
    assert effective_flags("local", records)["voice"]
    for environment in ("staging", "production"):
        assert effective_flags(environment, records) == {
            "voice": False,
            "minors": False,
            "public_ai": False,
        }
