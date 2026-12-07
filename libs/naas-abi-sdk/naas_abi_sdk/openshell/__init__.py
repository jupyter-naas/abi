"""A client of an OpenShell sandbox gateway (``naas-abi-sdk[openshell]``).

The gRPC-level code that the engine's sandbox adapter
(``naas_abi_core``'s ``coding_environment`` adapter ``openshell``) and the node
of an enrolled machine (``naas_abi_sdk.node``) share: the mTLS client, OpenShell
workspaces, sandboxes, their policy and its drafts, providers and provider profiles, commands
run to their end, and processes as byte streams under a wrapper that stops
every process they leave behind.

The extra pins ``openshell`` exactly: its gRPC stubs are a private module of
that package (``openshell._proto``), imported on first use. It needs Python
3.11 or later.
"""

from naas_abi_sdk.openshell.client import (
    LABEL_VALUE,
    PROCESS_MARKER_ENV,
    PROFILES_DIR,
    SANDBOX_HOME,
    SANDBOX_PROCESS_ENVIRONMENT,
    DraftWatch,
    EgressRule,
    OpenShellClient,
    OpenShellError,
    OpenShellProcess,
    ProcessOutput,
    call_error,
    egress_rules,
    endpoint_message,
    image_reference_ok,
    label_value,
    load_profiles,
    named_rules,
    policy_of,
    profile_message,
    random_name,
    sandbox_policy,
    short_name,
    stubs,
)

__all__ = [
    "LABEL_VALUE",
    "PROCESS_MARKER_ENV",
    "PROFILES_DIR",
    "SANDBOX_HOME",
    "SANDBOX_PROCESS_ENVIRONMENT",
    "DraftWatch",
    "EgressRule",
    "OpenShellClient",
    "OpenShellError",
    "OpenShellProcess",
    "ProcessOutput",
    "call_error",
    "egress_rules",
    "endpoint_message",
    "image_reference_ok",
    "label_value",
    "load_profiles",
    "named_rules",
    "policy_of",
    "profile_message",
    "random_name",
    "sandbox_policy",
    "short_name",
    "stubs",
]
