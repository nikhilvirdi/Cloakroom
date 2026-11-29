"""Test structured stderr logging and idempotent configuration."""

import json
import logging
import sys
from datetime import datetime, timedelta
from pathlib import Path
from uuid import UUID

import pytest

from cloakroom.cli import main
from cloakroom.observability import Event, LogLevel, configure_logging, log_event


def test_reconfigure_levels_without_duplicate_handlers(
    application_logger: logging.Logger, capsys: pytest.CaptureFixture[str]
) -> None:
    logger = configure_logging(LogLevel.ERROR)
    assert logger is application_logger
    handler = logger.handlers[0]
    log_event(logger, LogLevel.INFO, Event.CONFIGURATION_VALIDATED)
    assert configure_logging(LogLevel.INFO) is logger
    event_id = UUID(int=42)
    log_event(logger, LogLevel.INFO, Event.CONFIGURATION_VALIDATED, event_id=event_id)

    captured = capsys.readouterr()
    assert not captured.out
    assert logger.handlers == [handler]
    assert not logger.propagate
    assert len(captured.err.splitlines()) == 1
    entry = json.loads(captured.err)
    assert datetime.fromisoformat(entry.pop("timestamp")).utcoffset() == timedelta(0)
    assert entry == {
        "severity": "INFO",
        "logger": "cloakroom",
        "event": "configuration.validated",
        "event_id": str(event_id),
    }


@pytest.mark.parametrize("failure_at", ["write", "flush", "absent"])
def test_unavailable_stderr_does_not_expose_diagnostics_or_change_exit_status(
    application_logger: logging.Logger,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
    failure_at: str,
) -> None:
    class UnavailableStderr:
        def write(self, value: str) -> int:
            if failure_at == "write":
                raise BrokenPipeError("synthetic-private-device")
            return len(value)

        def flush(self) -> None:
            raise ValueError("synthetic-private-closed-stream")

    with monkeypatch.context() as context:
        context.setattr(sys, "stderr", None if failure_at == "absent" else UnavailableStderr())
        configure_logging(LogLevel.ERROR)
        application_logger.error("synthetic-private-message")
        assert main(["check-config", "--config-dir", str(tmp_path / "synthetic-private-dir")]) == 1
        with pytest.raises(SystemExit) as failure:
            main(["--synthetic-private-argument"])
        assert failure.value.code == 2
    capture = capsys.readouterr()
    assert not capture.out
    assert not capture.err
