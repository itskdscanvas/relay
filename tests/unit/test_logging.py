import logging

import pytest

from relay.core.logging import REDACTED, configure_logging, redact


def test_sensitive_values_are_redacted() -> None:
    event = redact(
        None,
        "info",
        {"event": "x", "password": "p", "session_token": "t", "properties": {}, "user_id": "u"},
    )
    assert event == {
        "event": "x",
        "password": REDACTED,
        "session_token": REDACTED,
        "properties": REDACTED,
        "user_id": "u",
    }


def test_exception_messages_stay_out_of_production_logs(
    capsys: pytest.CaptureFixture[str],
) -> None:
    configure_logging("INFO", include_exception_messages=False)
    try:
        raise ValueError("person@example.com already exists")
    except ValueError:
        logging.getLogger("library").exception("failed")
    output = capsys.readouterr().out
    assert "builtins.ValueError" in output
    assert "person@example.com" not in output
