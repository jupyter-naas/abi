"""Schedules of the remote modules: configured cron expressions as NATS takes them.

A module configuration keeps the in-engine cron dialect (croniter's: 5 fields,
or 6 with the seconds last, or an ``@`` macro); ``naas_abi_sdk.jobs.Cron``
takes the NATS one (6 fields, seconds first).
"""

from __future__ import annotations


def nats_cron(expression: str) -> str:
    """A configured cron expression in the form NATS schedules take.

    The configuration keeps the in-engine dialect: 5 fields (``min hour dom mon
    dow``), or 6 with the seconds **last** (croniter), or an ``@`` macro. NATS
    takes 6 fields with the seconds **first**.
    """
    expression = expression.strip()
    if expression.startswith("@"):
        return expression
    fields = expression.split()
    if len(fields) == 5:
        return " ".join(["0", *fields])
    if len(fields) == 6:
        return " ".join([fields[5], *fields[:5]])
    raise ValueError(f"cron needs 5 or 6 fields, got {expression!r}")
