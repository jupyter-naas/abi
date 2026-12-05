"""Async service facades: Python arguments and results, no engine dependency."""

from naas_abi_sdk.services._coding_environment import CodingEnvironmentService
from naas_abi_sdk.services._email import EmailService
from naas_abi_sdk.services._source_control import SourceControlService
from naas_abi_sdk.services.activity_log import ActivityLogService
from naas_abi_sdk.services.agent_session import AgentSessionService
from naas_abi_sdk.services.cache import CacheService
from naas_abi_sdk.services.dataset import DatasetService
from naas_abi_sdk.services.document import DocumentService
from naas_abi_sdk.services.event import EventService
from naas_abi_sdk.services.iam import IAMService
from naas_abi_sdk.services.identity import IdentityService
from naas_abi_sdk.services.keyvalue import KeyValueService
from naas_abi_sdk.services.model_registry import ModelRegistryService
from naas_abi_sdk.services.notification import NotificationService
from naas_abi_sdk.services.object_storage import ObjectStorageService
from naas_abi_sdk.services.secret import SecretService
from naas_abi_sdk.services.triple_store import TripleStoreService
from naas_abi_sdk.services.vector_store import VectorStoreService
from naas_abi_sdk.services.work import WorkService

FACTORIES = {
    "model_registry": ModelRegistryService,
    "object_storage": ObjectStorageService,
    "keyvalue": KeyValueService,
    "secret": SecretService,
    "cache": CacheService,
    "document": DocumentService,
    "email": EmailService,
    "activity_log": ActivityLogService,
    "agent_session": AgentSessionService,
    "source_control": SourceControlService,
    "coding_environment": CodingEnvironmentService,
    "dataset": DatasetService,
    "triple_store": TripleStoreService,
    "vector_store": VectorStoreService,
    "iam": IAMService,
    "identity": IdentityService,
    "notification": NotificationService,
    "work": WorkService,
}


def service_proxy(name, client, bus):
    if name == "bus":
        return client
    if name == "event":
        return EventService(client, bus)
    return FACTORIES[name](client)
