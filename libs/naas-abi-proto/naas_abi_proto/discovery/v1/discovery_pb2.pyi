from naas_abi_proto.common.v1 import common_pb2 as _common_pb2
from google.protobuf.internal import containers as _containers
from google.protobuf import descriptor as _descriptor
from google.protobuf import message as _message
from collections.abc import Iterable as _Iterable, Mapping as _Mapping
from typing import ClassVar as _ClassVar, Optional as _Optional, Union as _Union

DESCRIPTOR: _descriptor.FileDescriptor

class AgentSuggestion(_message.Message):
    __slots__ = ("label", "value", "description")
    LABEL_FIELD_NUMBER: _ClassVar[int]
    VALUE_FIELD_NUMBER: _ClassVar[int]
    DESCRIPTION_FIELD_NUMBER: _ClassVar[int]
    label: str
    value: str
    description: str
    def __init__(self, label: _Optional[str] = ..., value: _Optional[str] = ..., description: _Optional[str] = ...) -> None: ...

class AgentDescriptor(_message.Message):
    __slots__ = ("name", "description", "contract_major", "capabilities", "display_name", "avatar_url", "suggestions")
    NAME_FIELD_NUMBER: _ClassVar[int]
    DESCRIPTION_FIELD_NUMBER: _ClassVar[int]
    CONTRACT_MAJOR_FIELD_NUMBER: _ClassVar[int]
    CAPABILITIES_FIELD_NUMBER: _ClassVar[int]
    DISPLAY_NAME_FIELD_NUMBER: _ClassVar[int]
    AVATAR_URL_FIELD_NUMBER: _ClassVar[int]
    SUGGESTIONS_FIELD_NUMBER: _ClassVar[int]
    name: str
    description: str
    contract_major: int
    capabilities: _containers.RepeatedScalarFieldContainer[str]
    display_name: str
    avatar_url: str
    suggestions: _containers.RepeatedCompositeFieldContainer[AgentSuggestion]
    def __init__(self, name: _Optional[str] = ..., description: _Optional[str] = ..., contract_major: _Optional[int] = ..., capabilities: _Optional[_Iterable[str]] = ..., display_name: _Optional[str] = ..., avatar_url: _Optional[str] = ..., suggestions: _Optional[_Iterable[_Union[AgentSuggestion, _Mapping]]] = ...) -> None: ...

class JobTrigger(_message.Message):
    __slots__ = ("kind", "spec", "time_zone", "filter", "input")
    KIND_FIELD_NUMBER: _ClassVar[int]
    SPEC_FIELD_NUMBER: _ClassVar[int]
    TIME_ZONE_FIELD_NUMBER: _ClassVar[int]
    FILTER_FIELD_NUMBER: _ClassVar[int]
    INPUT_FIELD_NUMBER: _ClassVar[int]
    kind: str
    spec: str
    time_zone: str
    filter: str
    input: str
    def __init__(self, kind: _Optional[str] = ..., spec: _Optional[str] = ..., time_zone: _Optional[str] = ..., filter: _Optional[str] = ..., input: _Optional[str] = ...) -> None: ...

class JobDescriptor(_message.Message):
    __slots__ = ("name", "description", "contract_major", "triggers", "max_concurrency", "max_attempts", "timeout_seconds", "kind", "input_schema", "output_schema")
    NAME_FIELD_NUMBER: _ClassVar[int]
    DESCRIPTION_FIELD_NUMBER: _ClassVar[int]
    CONTRACT_MAJOR_FIELD_NUMBER: _ClassVar[int]
    TRIGGERS_FIELD_NUMBER: _ClassVar[int]
    MAX_CONCURRENCY_FIELD_NUMBER: _ClassVar[int]
    MAX_ATTEMPTS_FIELD_NUMBER: _ClassVar[int]
    TIMEOUT_SECONDS_FIELD_NUMBER: _ClassVar[int]
    KIND_FIELD_NUMBER: _ClassVar[int]
    INPUT_SCHEMA_FIELD_NUMBER: _ClassVar[int]
    OUTPUT_SCHEMA_FIELD_NUMBER: _ClassVar[int]
    name: str
    description: str
    contract_major: int
    triggers: _containers.RepeatedCompositeFieldContainer[JobTrigger]
    max_concurrency: int
    max_attempts: int
    timeout_seconds: float
    kind: str
    input_schema: str
    output_schema: str
    def __init__(self, name: _Optional[str] = ..., description: _Optional[str] = ..., contract_major: _Optional[int] = ..., triggers: _Optional[_Iterable[_Union[JobTrigger, _Mapping]]] = ..., max_concurrency: _Optional[int] = ..., max_attempts: _Optional[int] = ..., timeout_seconds: _Optional[float] = ..., kind: _Optional[str] = ..., input_schema: _Optional[str] = ..., output_schema: _Optional[str] = ...) -> None: ...

class Dependency(_message.Message):
    __slots__ = ("module_id", "contract_major")
    MODULE_ID_FIELD_NUMBER: _ClassVar[int]
    CONTRACT_MAJOR_FIELD_NUMBER: _ClassVar[int]
    module_id: str
    contract_major: int
    def __init__(self, module_id: _Optional[str] = ..., contract_major: _Optional[int] = ...) -> None: ...

class ModelDescriptor(_message.Message):
    __slots__ = ("name", "description", "kind")
    NAME_FIELD_NUMBER: _ClassVar[int]
    DESCRIPTION_FIELD_NUMBER: _ClassVar[int]
    KIND_FIELD_NUMBER: _ClassVar[int]
    name: str
    description: str
    kind: str
    def __init__(self, name: _Optional[str] = ..., description: _Optional[str] = ..., kind: _Optional[str] = ...) -> None: ...

class AppDescriptor(_message.Message):
    __slots__ = ("name", "title", "description", "category", "icon_emoji", "entry", "contract_major", "max_upload_bytes", "avatar_url")
    NAME_FIELD_NUMBER: _ClassVar[int]
    TITLE_FIELD_NUMBER: _ClassVar[int]
    DESCRIPTION_FIELD_NUMBER: _ClassVar[int]
    CATEGORY_FIELD_NUMBER: _ClassVar[int]
    ICON_EMOJI_FIELD_NUMBER: _ClassVar[int]
    ENTRY_FIELD_NUMBER: _ClassVar[int]
    CONTRACT_MAJOR_FIELD_NUMBER: _ClassVar[int]
    MAX_UPLOAD_BYTES_FIELD_NUMBER: _ClassVar[int]
    AVATAR_URL_FIELD_NUMBER: _ClassVar[int]
    name: str
    title: str
    description: str
    category: str
    icon_emoji: str
    entry: str
    contract_major: int
    max_upload_bytes: int
    avatar_url: str
    def __init__(self, name: _Optional[str] = ..., title: _Optional[str] = ..., description: _Optional[str] = ..., category: _Optional[str] = ..., icon_emoji: _Optional[str] = ..., entry: _Optional[str] = ..., contract_major: _Optional[int] = ..., max_upload_bytes: _Optional[int] = ..., avatar_url: _Optional[str] = ...) -> None: ...

class ModuleDescriptor(_message.Message):
    __slots__ = ("module_id", "package_version", "contract_major", "dependencies", "agents", "jobs", "models", "apps", "listers", "maps_digest")
    MODULE_ID_FIELD_NUMBER: _ClassVar[int]
    PACKAGE_VERSION_FIELD_NUMBER: _ClassVar[int]
    CONTRACT_MAJOR_FIELD_NUMBER: _ClassVar[int]
    DEPENDENCIES_FIELD_NUMBER: _ClassVar[int]
    AGENTS_FIELD_NUMBER: _ClassVar[int]
    JOBS_FIELD_NUMBER: _ClassVar[int]
    MODELS_FIELD_NUMBER: _ClassVar[int]
    APPS_FIELD_NUMBER: _ClassVar[int]
    LISTERS_FIELD_NUMBER: _ClassVar[int]
    MAPS_DIGEST_FIELD_NUMBER: _ClassVar[int]
    module_id: str
    package_version: str
    contract_major: int
    dependencies: _containers.RepeatedCompositeFieldContainer[Dependency]
    agents: _containers.RepeatedCompositeFieldContainer[AgentDescriptor]
    jobs: _containers.RepeatedCompositeFieldContainer[JobDescriptor]
    models: _containers.RepeatedCompositeFieldContainer[ModelDescriptor]
    apps: _containers.RepeatedCompositeFieldContainer[AppDescriptor]
    listers: _containers.RepeatedScalarFieldContainer[str]
    maps_digest: str
    def __init__(self, module_id: _Optional[str] = ..., package_version: _Optional[str] = ..., contract_major: _Optional[int] = ..., dependencies: _Optional[_Iterable[_Union[Dependency, _Mapping]]] = ..., agents: _Optional[_Iterable[_Union[AgentDescriptor, _Mapping]]] = ..., jobs: _Optional[_Iterable[_Union[JobDescriptor, _Mapping]]] = ..., models: _Optional[_Iterable[_Union[ModelDescriptor, _Mapping]]] = ..., apps: _Optional[_Iterable[_Union[AppDescriptor, _Mapping]]] = ..., listers: _Optional[_Iterable[str]] = ..., maps_digest: _Optional[str] = ...) -> None: ...

class Instance(_message.Message):
    __slots__ = ("descriptor", "instance_id", "status", "expires_at", "rollout_id", "service_account")
    DESCRIPTOR_FIELD_NUMBER: _ClassVar[int]
    INSTANCE_ID_FIELD_NUMBER: _ClassVar[int]
    STATUS_FIELD_NUMBER: _ClassVar[int]
    EXPIRES_AT_FIELD_NUMBER: _ClassVar[int]
    ROLLOUT_ID_FIELD_NUMBER: _ClassVar[int]
    SERVICE_ACCOUNT_FIELD_NUMBER: _ClassVar[int]
    descriptor: ModuleDescriptor
    instance_id: str
    status: str
    expires_at: float
    rollout_id: str
    service_account: str
    def __init__(self, descriptor: _Optional[_Union[ModuleDescriptor, _Mapping]] = ..., instance_id: _Optional[str] = ..., status: _Optional[str] = ..., expires_at: _Optional[float] = ..., rollout_id: _Optional[str] = ..., service_account: _Optional[str] = ...) -> None: ...

class RegisterRequest(_message.Message):
    __slots__ = ("context", "descriptor", "instance_id", "lease_token", "rollout_id", "rollout_modules")
    CONTEXT_FIELD_NUMBER: _ClassVar[int]
    DESCRIPTOR_FIELD_NUMBER: _ClassVar[int]
    INSTANCE_ID_FIELD_NUMBER: _ClassVar[int]
    LEASE_TOKEN_FIELD_NUMBER: _ClassVar[int]
    ROLLOUT_ID_FIELD_NUMBER: _ClassVar[int]
    ROLLOUT_MODULES_FIELD_NUMBER: _ClassVar[int]
    context: _common_pb2.CallContext
    descriptor: ModuleDescriptor
    instance_id: str
    lease_token: str
    rollout_id: str
    rollout_modules: _containers.RepeatedScalarFieldContainer[str]
    def __init__(self, context: _Optional[_Union[_common_pb2.CallContext, _Mapping]] = ..., descriptor: _Optional[_Union[ModuleDescriptor, _Mapping]] = ..., instance_id: _Optional[str] = ..., lease_token: _Optional[str] = ..., rollout_id: _Optional[str] = ..., rollout_modules: _Optional[_Iterable[str]] = ...) -> None: ...

class RegisterResponse(_message.Message):
    __slots__ = ("error", "instance", "lease_seconds")
    ERROR_FIELD_NUMBER: _ClassVar[int]
    INSTANCE_FIELD_NUMBER: _ClassVar[int]
    LEASE_SECONDS_FIELD_NUMBER: _ClassVar[int]
    error: _common_pb2.CallError
    instance: Instance
    lease_seconds: float
    def __init__(self, error: _Optional[_Union[_common_pb2.CallError, _Mapping]] = ..., instance: _Optional[_Union[Instance, _Mapping]] = ..., lease_seconds: _Optional[float] = ...) -> None: ...

class RenewRequest(_message.Message):
    __slots__ = ("context", "instance_id", "lease_token", "initialized", "draining")
    CONTEXT_FIELD_NUMBER: _ClassVar[int]
    INSTANCE_ID_FIELD_NUMBER: _ClassVar[int]
    LEASE_TOKEN_FIELD_NUMBER: _ClassVar[int]
    INITIALIZED_FIELD_NUMBER: _ClassVar[int]
    DRAINING_FIELD_NUMBER: _ClassVar[int]
    context: _common_pb2.CallContext
    instance_id: str
    lease_token: str
    initialized: bool
    draining: bool
    def __init__(self, context: _Optional[_Union[_common_pb2.CallContext, _Mapping]] = ..., instance_id: _Optional[str] = ..., lease_token: _Optional[str] = ..., initialized: bool = ..., draining: bool = ...) -> None: ...

class RenewResponse(_message.Message):
    __slots__ = ("error", "instance", "lease_seconds")
    ERROR_FIELD_NUMBER: _ClassVar[int]
    INSTANCE_FIELD_NUMBER: _ClassVar[int]
    LEASE_SECONDS_FIELD_NUMBER: _ClassVar[int]
    error: _common_pb2.CallError
    instance: Instance
    lease_seconds: float
    def __init__(self, error: _Optional[_Union[_common_pb2.CallError, _Mapping]] = ..., instance: _Optional[_Union[Instance, _Mapping]] = ..., lease_seconds: _Optional[float] = ...) -> None: ...

class UnregisterRequest(_message.Message):
    __slots__ = ("context", "instance_id", "lease_token")
    CONTEXT_FIELD_NUMBER: _ClassVar[int]
    INSTANCE_ID_FIELD_NUMBER: _ClassVar[int]
    LEASE_TOKEN_FIELD_NUMBER: _ClassVar[int]
    context: _common_pb2.CallContext
    instance_id: str
    lease_token: str
    def __init__(self, context: _Optional[_Union[_common_pb2.CallContext, _Mapping]] = ..., instance_id: _Optional[str] = ..., lease_token: _Optional[str] = ...) -> None: ...

class UnregisterResponse(_message.Message):
    __slots__ = ("error",)
    ERROR_FIELD_NUMBER: _ClassVar[int]
    error: _common_pb2.CallError
    def __init__(self, error: _Optional[_Union[_common_pb2.CallError, _Mapping]] = ...) -> None: ...

class GetModuleRequest(_message.Message):
    __slots__ = ("context", "module_id", "contract_major")
    CONTEXT_FIELD_NUMBER: _ClassVar[int]
    MODULE_ID_FIELD_NUMBER: _ClassVar[int]
    CONTRACT_MAJOR_FIELD_NUMBER: _ClassVar[int]
    context: _common_pb2.CallContext
    module_id: str
    contract_major: int
    def __init__(self, context: _Optional[_Union[_common_pb2.CallContext, _Mapping]] = ..., module_id: _Optional[str] = ..., contract_major: _Optional[int] = ...) -> None: ...

class GetModuleResponse(_message.Message):
    __slots__ = ("error", "instances")
    ERROR_FIELD_NUMBER: _ClassVar[int]
    INSTANCES_FIELD_NUMBER: _ClassVar[int]
    error: _common_pb2.CallError
    instances: _containers.RepeatedCompositeFieldContainer[Instance]
    def __init__(self, error: _Optional[_Union[_common_pb2.CallError, _Mapping]] = ..., instances: _Optional[_Iterable[_Union[Instance, _Mapping]]] = ...) -> None: ...

class ListModulesRequest(_message.Message):
    __slots__ = ("context", "limit", "after_instance_id")
    CONTEXT_FIELD_NUMBER: _ClassVar[int]
    LIMIT_FIELD_NUMBER: _ClassVar[int]
    AFTER_INSTANCE_ID_FIELD_NUMBER: _ClassVar[int]
    context: _common_pb2.CallContext
    limit: int
    after_instance_id: str
    def __init__(self, context: _Optional[_Union[_common_pb2.CallContext, _Mapping]] = ..., limit: _Optional[int] = ..., after_instance_id: _Optional[str] = ...) -> None: ...

class ListModulesResponse(_message.Message):
    __slots__ = ("error", "instances", "next_after_instance_id")
    ERROR_FIELD_NUMBER: _ClassVar[int]
    INSTANCES_FIELD_NUMBER: _ClassVar[int]
    NEXT_AFTER_INSTANCE_ID_FIELD_NUMBER: _ClassVar[int]
    error: _common_pb2.CallError
    instances: _containers.RepeatedCompositeFieldContainer[Instance]
    next_after_instance_id: str
    def __init__(self, error: _Optional[_Union[_common_pb2.CallError, _Mapping]] = ..., instances: _Optional[_Iterable[_Union[Instance, _Mapping]]] = ..., next_after_instance_id: _Optional[str] = ...) -> None: ...

class EvictRequest(_message.Message):
    __slots__ = ("context", "instance_id")
    CONTEXT_FIELD_NUMBER: _ClassVar[int]
    INSTANCE_ID_FIELD_NUMBER: _ClassVar[int]
    context: _common_pb2.CallContext
    instance_id: str
    def __init__(self, context: _Optional[_Union[_common_pb2.CallContext, _Mapping]] = ..., instance_id: _Optional[str] = ...) -> None: ...

class EvictResponse(_message.Message):
    __slots__ = ("error", "instance")
    ERROR_FIELD_NUMBER: _ClassVar[int]
    INSTANCE_FIELD_NUMBER: _ClassVar[int]
    error: _common_pb2.CallError
    instance: Instance
    def __init__(self, error: _Optional[_Union[_common_pb2.CallError, _Mapping]] = ..., instance: _Optional[_Union[Instance, _Mapping]] = ...) -> None: ...

class RegistryRecord(_message.Message):
    __slots__ = ("instance", "owner", "lease_hash", "initialized", "draining", "rollout_id", "registered_at", "rollout_modules")
    INSTANCE_FIELD_NUMBER: _ClassVar[int]
    OWNER_FIELD_NUMBER: _ClassVar[int]
    LEASE_HASH_FIELD_NUMBER: _ClassVar[int]
    INITIALIZED_FIELD_NUMBER: _ClassVar[int]
    DRAINING_FIELD_NUMBER: _ClassVar[int]
    ROLLOUT_ID_FIELD_NUMBER: _ClassVar[int]
    REGISTERED_AT_FIELD_NUMBER: _ClassVar[int]
    ROLLOUT_MODULES_FIELD_NUMBER: _ClassVar[int]
    instance: Instance
    owner: str
    lease_hash: str
    initialized: bool
    draining: bool
    rollout_id: str
    registered_at: float
    rollout_modules: _containers.RepeatedScalarFieldContainer[str]
    def __init__(self, instance: _Optional[_Union[Instance, _Mapping]] = ..., owner: _Optional[str] = ..., lease_hash: _Optional[str] = ..., initialized: bool = ..., draining: bool = ..., rollout_id: _Optional[str] = ..., registered_at: _Optional[float] = ..., rollout_modules: _Optional[_Iterable[str]] = ...) -> None: ...

class RegistryState(_message.Message):
    __slots__ = ("records",)
    RECORDS_FIELD_NUMBER: _ClassVar[int]
    records: _containers.RepeatedCompositeFieldContainer[RegistryRecord]
    def __init__(self, records: _Optional[_Iterable[_Union[RegistryRecord, _Mapping]]] = ...) -> None: ...

class AuthorizeAgentRequest(_message.Message):
    __slots__ = ("context", "instance_id", "lease_token", "agent_name", "caller_token", "new_invocation", "operation", "invocation_id", "run_owner")
    CONTEXT_FIELD_NUMBER: _ClassVar[int]
    INSTANCE_ID_FIELD_NUMBER: _ClassVar[int]
    LEASE_TOKEN_FIELD_NUMBER: _ClassVar[int]
    AGENT_NAME_FIELD_NUMBER: _ClassVar[int]
    CALLER_TOKEN_FIELD_NUMBER: _ClassVar[int]
    NEW_INVOCATION_FIELD_NUMBER: _ClassVar[int]
    OPERATION_FIELD_NUMBER: _ClassVar[int]
    INVOCATION_ID_FIELD_NUMBER: _ClassVar[int]
    RUN_OWNER_FIELD_NUMBER: _ClassVar[int]
    context: _common_pb2.CallContext
    instance_id: str
    lease_token: str
    agent_name: str
    caller_token: str
    new_invocation: bool
    operation: str
    invocation_id: str
    run_owner: str
    def __init__(self, context: _Optional[_Union[_common_pb2.CallContext, _Mapping]] = ..., instance_id: _Optional[str] = ..., lease_token: _Optional[str] = ..., agent_name: _Optional[str] = ..., caller_token: _Optional[str] = ..., new_invocation: bool = ..., operation: _Optional[str] = ..., invocation_id: _Optional[str] = ..., run_owner: _Optional[str] = ...) -> None: ...

class AuthorizeAgentResponse(_message.Message):
    __slots__ = ("error", "caller_identity", "caller_admin", "run_authorized")
    ERROR_FIELD_NUMBER: _ClassVar[int]
    CALLER_IDENTITY_FIELD_NUMBER: _ClassVar[int]
    CALLER_ADMIN_FIELD_NUMBER: _ClassVar[int]
    RUN_AUTHORIZED_FIELD_NUMBER: _ClassVar[int]
    error: _common_pb2.CallError
    caller_identity: str
    caller_admin: bool
    run_authorized: bool
    def __init__(self, error: _Optional[_Union[_common_pb2.CallError, _Mapping]] = ..., caller_identity: _Optional[str] = ..., caller_admin: bool = ..., run_authorized: bool = ...) -> None: ...

class AuthorizeModelRequest(_message.Message):
    __slots__ = ("context", "instance_id", "lease_token", "model_name", "caller_token")
    CONTEXT_FIELD_NUMBER: _ClassVar[int]
    INSTANCE_ID_FIELD_NUMBER: _ClassVar[int]
    LEASE_TOKEN_FIELD_NUMBER: _ClassVar[int]
    MODEL_NAME_FIELD_NUMBER: _ClassVar[int]
    CALLER_TOKEN_FIELD_NUMBER: _ClassVar[int]
    context: _common_pb2.CallContext
    instance_id: str
    lease_token: str
    model_name: str
    caller_token: str
    def __init__(self, context: _Optional[_Union[_common_pb2.CallContext, _Mapping]] = ..., instance_id: _Optional[str] = ..., lease_token: _Optional[str] = ..., model_name: _Optional[str] = ..., caller_token: _Optional[str] = ...) -> None: ...

class AuthorizeModelResponse(_message.Message):
    __slots__ = ("error", "caller_identity", "caller_admin")
    ERROR_FIELD_NUMBER: _ClassVar[int]
    CALLER_IDENTITY_FIELD_NUMBER: _ClassVar[int]
    CALLER_ADMIN_FIELD_NUMBER: _ClassVar[int]
    error: _common_pb2.CallError
    caller_identity: str
    caller_admin: bool
    def __init__(self, error: _Optional[_Union[_common_pb2.CallError, _Mapping]] = ..., caller_identity: _Optional[str] = ..., caller_admin: bool = ...) -> None: ...

class AuthorizeAppRequest(_message.Message):
    __slots__ = ("context", "instance_id", "lease_token", "app_name", "caller_token")
    CONTEXT_FIELD_NUMBER: _ClassVar[int]
    INSTANCE_ID_FIELD_NUMBER: _ClassVar[int]
    LEASE_TOKEN_FIELD_NUMBER: _ClassVar[int]
    APP_NAME_FIELD_NUMBER: _ClassVar[int]
    CALLER_TOKEN_FIELD_NUMBER: _ClassVar[int]
    context: _common_pb2.CallContext
    instance_id: str
    lease_token: str
    app_name: str
    caller_token: str
    def __init__(self, context: _Optional[_Union[_common_pb2.CallContext, _Mapping]] = ..., instance_id: _Optional[str] = ..., lease_token: _Optional[str] = ..., app_name: _Optional[str] = ..., caller_token: _Optional[str] = ...) -> None: ...

class AuthorizeAppResponse(_message.Message):
    __slots__ = ("error", "caller_identity", "caller_admin", "caller_user_id", "caller_principal_id", "caller_principal_kind", "caller_principal_name")
    ERROR_FIELD_NUMBER: _ClassVar[int]
    CALLER_IDENTITY_FIELD_NUMBER: _ClassVar[int]
    CALLER_ADMIN_FIELD_NUMBER: _ClassVar[int]
    CALLER_USER_ID_FIELD_NUMBER: _ClassVar[int]
    CALLER_PRINCIPAL_ID_FIELD_NUMBER: _ClassVar[int]
    CALLER_PRINCIPAL_KIND_FIELD_NUMBER: _ClassVar[int]
    CALLER_PRINCIPAL_NAME_FIELD_NUMBER: _ClassVar[int]
    error: _common_pb2.CallError
    caller_identity: str
    caller_admin: bool
    caller_user_id: str
    caller_principal_id: str
    caller_principal_kind: str
    caller_principal_name: str
    def __init__(self, error: _Optional[_Union[_common_pb2.CallError, _Mapping]] = ..., caller_identity: _Optional[str] = ..., caller_admin: bool = ..., caller_user_id: _Optional[str] = ..., caller_principal_id: _Optional[str] = ..., caller_principal_kind: _Optional[str] = ..., caller_principal_name: _Optional[str] = ...) -> None: ...

class AuthorizeJobRequest(_message.Message):
    __slots__ = ("context", "instance_id", "lease_token", "job_name", "operation", "run_id", "caller_token", "stored_at")
    CONTEXT_FIELD_NUMBER: _ClassVar[int]
    INSTANCE_ID_FIELD_NUMBER: _ClassVar[int]
    LEASE_TOKEN_FIELD_NUMBER: _ClassVar[int]
    JOB_NAME_FIELD_NUMBER: _ClassVar[int]
    OPERATION_FIELD_NUMBER: _ClassVar[int]
    RUN_ID_FIELD_NUMBER: _ClassVar[int]
    CALLER_TOKEN_FIELD_NUMBER: _ClassVar[int]
    STORED_AT_FIELD_NUMBER: _ClassVar[int]
    context: _common_pb2.CallContext
    instance_id: str
    lease_token: str
    job_name: str
    operation: str
    run_id: str
    caller_token: str
    stored_at: float
    def __init__(self, context: _Optional[_Union[_common_pb2.CallContext, _Mapping]] = ..., instance_id: _Optional[str] = ..., lease_token: _Optional[str] = ..., job_name: _Optional[str] = ..., operation: _Optional[str] = ..., run_id: _Optional[str] = ..., caller_token: _Optional[str] = ..., stored_at: _Optional[float] = ...) -> None: ...

class AuthorizeJobResponse(_message.Message):
    __slots__ = ("error", "caller_identity")
    ERROR_FIELD_NUMBER: _ClassVar[int]
    CALLER_IDENTITY_FIELD_NUMBER: _ClassVar[int]
    error: _common_pb2.CallError
    caller_identity: str
    def __init__(self, error: _Optional[_Union[_common_pb2.CallError, _Mapping]] = ..., caller_identity: _Optional[str] = ...) -> None: ...

class ListedResource(_message.Message):
    __slots__ = ("name", "id", "label", "description")
    NAME_FIELD_NUMBER: _ClassVar[int]
    ID_FIELD_NUMBER: _ClassVar[int]
    LABEL_FIELD_NUMBER: _ClassVar[int]
    DESCRIPTION_FIELD_NUMBER: _ClassVar[int]
    name: str
    id: str
    label: str
    description: str
    def __init__(self, name: _Optional[str] = ..., id: _Optional[str] = ..., label: _Optional[str] = ..., description: _Optional[str] = ...) -> None: ...

class ListerQuery(_message.Message):
    __slots__ = ("context", "service", "type", "container", "text", "after", "limit")
    CONTEXT_FIELD_NUMBER: _ClassVar[int]
    SERVICE_FIELD_NUMBER: _ClassVar[int]
    TYPE_FIELD_NUMBER: _ClassVar[int]
    CONTAINER_FIELD_NUMBER: _ClassVar[int]
    TEXT_FIELD_NUMBER: _ClassVar[int]
    AFTER_FIELD_NUMBER: _ClassVar[int]
    LIMIT_FIELD_NUMBER: _ClassVar[int]
    context: _common_pb2.CallContext
    service: str
    type: str
    container: str
    text: str
    after: str
    limit: int
    def __init__(self, context: _Optional[_Union[_common_pb2.CallContext, _Mapping]] = ..., service: _Optional[str] = ..., type: _Optional[str] = ..., container: _Optional[str] = ..., text: _Optional[str] = ..., after: _Optional[str] = ..., limit: _Optional[int] = ...) -> None: ...

class ListerPage(_message.Message):
    __slots__ = ("error", "items", "more")
    ERROR_FIELD_NUMBER: _ClassVar[int]
    ITEMS_FIELD_NUMBER: _ClassVar[int]
    MORE_FIELD_NUMBER: _ClassVar[int]
    error: _common_pb2.CallError
    items: _containers.RepeatedCompositeFieldContainer[ListedResource]
    more: bool
    def __init__(self, error: _Optional[_Union[_common_pb2.CallError, _Mapping]] = ..., items: _Optional[_Iterable[_Union[ListedResource, _Mapping]]] = ..., more: bool = ...) -> None: ...

class MapsManifest(_message.Message):
    __slots__ = ("kind", "path", "manifest_json")
    KIND_FIELD_NUMBER: _ClassVar[int]
    PATH_FIELD_NUMBER: _ClassVar[int]
    MANIFEST_JSON_FIELD_NUMBER: _ClassVar[int]
    kind: str
    path: str
    manifest_json: str
    def __init__(self, kind: _Optional[str] = ..., path: _Optional[str] = ..., manifest_json: _Optional[str] = ...) -> None: ...

class MapsManifestsRequest(_message.Message):
    __slots__ = ("context",)
    CONTEXT_FIELD_NUMBER: _ClassVar[int]
    context: _common_pb2.CallContext
    def __init__(self, context: _Optional[_Union[_common_pb2.CallContext, _Mapping]] = ...) -> None: ...

class MapsManifestsResponse(_message.Message):
    __slots__ = ("error", "manifests", "digest")
    ERROR_FIELD_NUMBER: _ClassVar[int]
    MANIFESTS_FIELD_NUMBER: _ClassVar[int]
    DIGEST_FIELD_NUMBER: _ClassVar[int]
    error: _common_pb2.CallError
    manifests: _containers.RepeatedCompositeFieldContainer[MapsManifest]
    digest: str
    def __init__(self, error: _Optional[_Union[_common_pb2.CallError, _Mapping]] = ..., manifests: _Optional[_Iterable[_Union[MapsManifest, _Mapping]]] = ..., digest: _Optional[str] = ...) -> None: ...
