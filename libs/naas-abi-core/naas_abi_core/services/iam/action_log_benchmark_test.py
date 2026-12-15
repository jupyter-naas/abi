"""The action log's micro-benchmark runs (its numbers are read by hand, #1865)."""

from naas_abi_core.services.iam import action_log
from naas_abi_core.services.iam.action_log_benchmark import flush_cost_us, run


def test_the_benchmark_measures_each_case_and_leaves_no_log():
    results = run(calls=50)
    assert [r.case for r in results] == [
        "allowed read (not recorded)",
        "allowed write (recorded)",
        "denied (recorded)",
    ]
    assert all(r.off_us > 0 and r.on_us > 0 for r in results)
    assert flush_cost_us(records=20) > 0
    assert action_log.current() is None
