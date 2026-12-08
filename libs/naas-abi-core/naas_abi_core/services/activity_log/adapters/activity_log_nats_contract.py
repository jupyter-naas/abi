"""Wire-level NATS contract shared by activity_log's primary and secondary
adapters -- the subject prefix and auth header name both sides must agree on.

Deliberately its own module, sibling to ``primary/`` and ``secondary/``, not
owned by either: a secondary adapter importing constants from a primary
adapter's module (or vice versa) would make one adapter depend on the other,
which defeats the point of the hexagonal split -- primary and secondary
adapters are independent implementations connected only through the domain,
never directly on each other. Both
``adapters/primary/activity_log__primary_adapter__NATS.py`` and
``adapters/secondary/ActivityLogSecondaryAdapterNATSClient.py`` import
from here instead.

See ``naas_abi_core/proto/activity_log/v1/activity_log.proto`` for the
full wire contract this pairs with.
"""

SERVICE_NAME = "activity_log"
SERVICE_VERSION = "1.0.0"
SUBJECT_PREFIX = "abi.svc.activity_log.v1"
# Streamed queries: transfer/v1 sessions, operations ``query`` (one actor's
# log, metadata a QueryRequest) and ``query_across`` (every actor's, by time,
# metadata a QueryAcross).
TRANSFER_PREFIX = f"{SUBJECT_PREFIX}.transfer"

# Header carrying the caller's engine token (see naas_abi_core.engine.nats_auth).
# The client attaches the token under this exact header name -- both sides
# of this contract must agree on it.
AUTH_HEADER = "Nats-Auth-Token"
