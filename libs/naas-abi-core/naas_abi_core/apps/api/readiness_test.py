from naas_abi_core.apps.api.readiness import Readiness


class Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


def test_it_is_not_ready_before_the_start_up_is_done():
    readiness = Readiness("all")
    assert readiness.check(started=False) == (
        503,
        {"status": "starting", "mode": "all"},
    )


def test_one_process_is_ready_once_started():
    assert Readiness("all").check(started=True) == (
        200,
        {"status": "ready", "mode": "all"},
    )


def test_the_api_alone_is_ready_only_while_the_serving_engine_answers():
    clock = Clock()
    answers = [True]

    def probe() -> None:
        if not answers[-1]:
            raise TimeoutError("no responders")

    readiness = Readiness("api", probe, ttl=5, clock=clock)
    assert readiness.check(started=True)[0] == 200

    answers.append(False)
    clock.now = 2  # within the TTL: the last answer stands
    assert readiness.check(started=True)[0] == 200
    clock.now = 6
    code, body = readiness.check(started=True)
    assert code == 503
    assert body == {"status": "engine unreachable", "mode": "api"}


def test_the_probe_is_not_asked_before_the_start_up_is_done():
    asked: list[bool] = []
    readiness = Readiness("api", lambda: asked.append(True))
    readiness.check(started=False)
    assert asked == []
