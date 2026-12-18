"""A worker that cannot start stops the API instead of being restarted into the
same failure (#1797)."""

import os
import signal

from naas_abi_core.apps.api import workers


def test_outside_a_worker_of_several_nothing_is_stopped(monkeypatch):
    kills: list = []
    monkeypatch.setattr(os, "kill", lambda *args: kills.append(args))

    assert workers.worker_start_failed("boom", {}) is False
    assert kills == []


def test_a_worker_records_why_and_stops_its_supervisor(monkeypatch, tmp_path):
    kills: list = []
    monkeypatch.setattr(os, "kill", lambda *args: kills.append(args))
    record = tmp_path / "start.log"

    stopped = workers.worker_start_failed(
        "SecretsKeyMissing: no key", {workers.START_FAILURE_ENV: str(record)}
    )

    assert stopped is True
    assert kills == [(os.getppid(), signal.SIGTERM)]
    assert "SecretsKeyMissing: no key" in record.read_text()
    assert workers.start_failure(str(record)).endswith("SecretsKeyMissing: no key")


def test_the_record_lives_for_the_block(monkeypatch):
    environ: dict[str, str] = {}

    with workers.start_failure_record(environ) as path:
        assert environ[workers.START_FAILURE_ENV] == path
        assert workers.start_failure(path) is None
        with open(path, "a") as record:
            record.write("[pid 1] failed\n")
        assert workers.start_failure(path) == "[pid 1] failed"

    assert workers.START_FAILURE_ENV not in environ
    assert not os.path.exists(path)
    assert workers.start_failure(path) is None


def test_a_record_already_named_is_restored(monkeypatch):
    environ = {workers.START_FAILURE_ENV: "/elsewhere"}

    with workers.start_failure_record(environ):
        assert environ[workers.START_FAILURE_ENV] != "/elsewhere"

    assert environ[workers.START_FAILURE_ENV] == "/elsewhere"
