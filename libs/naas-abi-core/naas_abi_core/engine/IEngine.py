from __future__ import annotations

from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable

from naas_abi_core.services.activity_log.ActivityLogService import ActivityLogService
from naas_abi_core.services.bus.BusService import BusService
from naas_abi_core.services.cache.CacheService import CacheService
from naas_abi_core.services.coding_environment.CodingEnvironmentService import (
    CodingEnvironmentService,
)
from naas_abi_core.services.dataset.DatasetService import DatasetService
from naas_abi_core.services.document.DocumentService import DocumentService
from naas_abi_core.services.email.EmailService import EmailService
from naas_abi_core.services.event.EventService import EventService
from naas_abi_core.services.iam.IAMPorts import IIAMService
from naas_abi_core.services.identity.IdentityPorts import IIdentityService
from naas_abi_core.services.keyvalue.KeyValueService import KeyValueService
from naas_abi_core.services.model_registry.ModelRegistryService import (
    ModelRegistryService,
)
from naas_abi_core.services.notification.NotificationPorts import (
    INotificationDomain,
)
from naas_abi_core.services.object_storage.ObjectStorageService import (
    ObjectStorageService,
)
from naas_abi_core.services.secret.Secret import Secret
from naas_abi_core.services.source_control.SourceControlService import (
    SourceControlService,
)
from naas_abi_core.services.triple_store.TripleStoreService import TripleStoreService
from naas_abi_core.services.vector_store.VectorStoreService import VectorStoreService

if TYPE_CHECKING:
    from naas_abi_core.module.Module import BaseModule

    # Imported for its type only.
    from naas_abi_core.services.agent_session.AgentSessionPorts import (
        AgentSessions,
    )
    from naas_abi_core.services.triple_store_snapshot.TripleStoreSnapshotService import (
        TripleStoreSnapshotService,
    )
    from naas_abi_core.services.work.WorkPorts import Work


@runtime_checkable
class ServicesAware(Protocol):
    def set_services(self, services: IEngine.Services) -> None: ...


class IEngine:
    class Services:
        __object_storage: ObjectStorageService | None
        __dataset: DatasetService | None
        __document: DocumentService | None
        __triple_store: TripleStoreService | None
        __vector_store: VectorStoreService | None
        __secret: Secret | None
        __bus: BusService | None
        __kv: KeyValueService | None
        __email: EmailService | None
        __cache: CacheService | None
        __events: EventService | None
        __activity_log: ActivityLogService | None
        __model_registry: ModelRegistryService | None
        __coding_environment: CodingEnvironmentService | None
        __source_control: SourceControlService | None
        __iam: IIAMService | None
        __identity: IIdentityService | None
        __agent_session: AgentSessions | None
        __notification: INotificationDomain | None
        __work: Work | None
        __triple_store_snapshot: TripleStoreSnapshotService | None

        def __init__(
            self,
            object_storage: ObjectStorageService | None = None,
            dataset: DatasetService | None = None,
            triple_store: TripleStoreService | None = None,
            vector_store: VectorStoreService | None = None,
            secret: Secret | None = None,
            bus: BusService | None = None,
            kv: KeyValueService | None = None,
            email: EmailService | None = None,
            cache: CacheService | None = None,
            events: EventService | None = None,
            activity_log: ActivityLogService | None = None,
            model_registry: ModelRegistryService | None = None,
            coding_environment: CodingEnvironmentService | None = None,
            source_control: SourceControlService | None = None,
            document: DocumentService | None = None,
            iam: IIAMService | None = None,
            identity: IIdentityService | None = None,
            agent_session: AgentSessions | None = None,
            notification: INotificationDomain | None = None,
            work: Work | None = None,
            triple_store_snapshot: TripleStoreSnapshotService | None = None,
        ):
            self.__object_storage = object_storage
            self.__dataset = dataset
            self.__document = document
            self.__triple_store = triple_store
            self.__vector_store = vector_store
            self.__secret = secret
            self.__bus = bus
            self.__kv = kv
            self.__email = email
            self.__cache = cache
            self.__events = events
            self.__activity_log = activity_log
            self.__model_registry = model_registry
            self.__coding_environment = coding_environment
            self.__source_control = source_control
            self.__iam = iam
            self.__identity = identity
            self.__agent_session = agent_session
            self.__notification = notification
            self.__work = work
            self.__triple_store_snapshot = triple_store_snapshot

        @property
        def kv(self) -> KeyValueService:
            assert self.__kv is not None, "KV service is not initialized"
            return self.__kv

        def kv_available(self) -> bool:
            return self.__kv is not None

        @property
        def object_storage(self) -> ObjectStorageService:
            assert self.__object_storage is not None, (
                "Object storage service is not initialized"
            )
            return self.__object_storage

        def object_storage_available(self) -> bool:
            return self.__object_storage is not None

        @property
        def dataset(self) -> DatasetService:
            assert self.__dataset is not None, "Dataset service is not initialized"
            return self.__dataset

        def dataset_available(self) -> bool:
            return self.__dataset is not None

        @property
        def document(self) -> DocumentService:
            assert self.__document is not None, "Document service is not initialized"
            return self.__document

        def document_available(self) -> bool:
            return self.__document is not None

        @property
        def triple_store(self) -> TripleStoreService:
            assert self.__triple_store is not None, (
                "Triple store service is not initialized"
            )
            return self.__triple_store

        def triple_store_available(self) -> bool:
            return self.__triple_store is not None

        @property
        def triple_store_snapshot(self) -> TripleStoreSnapshotService:
            """Snapshots of the triple store to object storage, and their restore:
            built over the two services when both are loaded and
            ``services.triple_store.snapshots.enabled``."""
            assert self.__triple_store_snapshot is not None, (
                "Triple store snapshot service is not initialized"
            )
            return self.__triple_store_snapshot

        def triple_store_snapshot_available(self) -> bool:
            return self.__triple_store_snapshot is not None

        def set_triple_store_snapshot(
            self, service: TripleStoreSnapshotService | None
        ) -> None:
            self.__triple_store_snapshot = service

        @property
        def vector_store(self) -> VectorStoreService:
            assert self.__vector_store is not None, (
                "Vector store service is not initialized"
            )
            return self.__vector_store

        def vector_store_available(self) -> bool:
            return self.__vector_store is not None

        @property
        def secret(self) -> Secret:
            assert self.__secret is not None, "Secret service is not initialized"
            return self.__secret

        def secret_available(self) -> bool:
            return self.__secret is not None

        def bus_available(self) -> bool:
            return self.__bus is not None

        @property
        def bus(self) -> BusService:
            assert self.__bus is not None, "Bus service is not initialized"
            return self.__bus

        @property
        def email(self) -> EmailService:
            assert self.__email is not None, "Email service is not initialized"
            return self.__email

        def email_available(self) -> bool:
            return self.__email is not None

        @property
        def cache(self) -> CacheService:
            assert self.__cache is not None, "Cache service is not initialized"
            return self.__cache

        def cache_available(self) -> bool:
            return self.__cache is not None

        @property
        def events(self) -> EventService:
            assert self.__events is not None, "Event service is not initialized"
            return self.__events

        def events_available(self) -> bool:
            return self.__events is not None

        @property
        def activity_log(self) -> ActivityLogService:
            assert self.__activity_log is not None, (
                "Activity log service is not initialized"
            )
            return self.__activity_log

        def activity_log_available(self) -> bool:
            return self.__activity_log is not None

        @property
        def model_registry(self) -> ModelRegistryService:
            assert self.__model_registry is not None, (
                "Model registry service is not initialized"
            )
            return self.__model_registry

        def model_registry_available(self) -> bool:
            return self.__model_registry is not None

        @property
        def coding_environment(self) -> CodingEnvironmentService:
            assert self.__coding_environment is not None, (
                "Coding environment service is not initialized"
            )
            return self.__coding_environment

        def coding_environment_available(self) -> bool:
            return self.__coding_environment is not None

        @property
        def source_control(self) -> SourceControlService:
            assert self.__source_control is not None, (
                "Source control service is not initialized"
            )
            return self.__source_control

        def source_control_available(self) -> bool:
            return self.__source_control is not None

        @property
        def agent_session(self) -> AgentSessions:
            """Agent sessions, when configured: the service on the serving engine,
            its NATS client on a client engine."""
            assert self.__agent_session is not None, (
                "Agent session service is not initialized"
            )
            return self.__agent_session

        def agent_session_available(self) -> bool:
            return self.__agent_session is not None

        @property
        def work(self) -> Work:
            """The work service, when configured: the owner on the serving engine
            (it serves in the process that holds the work lease), its NATS client
            on a client engine."""
            assert self.__work is not None, "Work service is not initialized"
            return self.__work

        def work_available(self) -> bool:
            return self.__work is not None

        @property
        def iam(self) -> IIAMService:
            """IAM: in process on the serving engine, over NATS on a client engine."""
            assert self.__iam is not None, "IAM service is not initialized"
            return self.__iam

        def iam_available(self) -> bool:
            return self.__iam is not None

        @property
        def identity(self) -> IIdentityService:
            """The OIDC providers the engine trusts: in process on the serving
            engine, over NATS on a client engine."""
            assert self.__identity is not None, "Identity service is not initialized"
            return self.__identity

        def identity_available(self) -> bool:
            return self.__identity is not None

        @property
        def notification(self) -> INotificationDomain:
            """The notification service: the owner on the serving engine, a
            NATS facade in a module's dependencies and on a client engine."""
            assert self.__notification is not None, (
                "Notification service is not initialized"
            )
            return self.__notification

        def notification_available(self) -> bool:
            return self.__notification is not None

        def notification_owner(self) -> Any:
            """The ``NotificationService`` this engine owns, else None (a
            facade over NATS, or no service)."""
            from naas_abi_core.services.notification.NotificationService import (
                NotificationService,
            )

            service = self.__notification
            return service if isinstance(service, NotificationService) else None

        @property
        def all(
            self,
        ) -> list[
            ObjectStorageService
            | None
            | DatasetService
            | DocumentService
            | TripleStoreService
            | VectorStoreService
            | Secret
            | BusService
            | KeyValueService
            | EmailService
            | CacheService
            | EventService
            | ActivityLogService
            | ModelRegistryService
            | CodingEnvironmentService
            | SourceControlService
            | AgentSessions
            | IIAMService
            | IIdentityService
            | INotificationDomain
            | Work
        ]:
            return [
                self.__iam,
                self.__identity,
                self.__object_storage,
                self.__dataset,
                self.__document,
                self.__triple_store,
                self.__vector_store,
                self.__secret,
                self.__bus,
                self.__kv,
                self.__email,
                self.__cache,
                self.__events,
                self.__activity_log,
                self.__model_registry,
                self.__coding_environment,
                self.__source_control,
                self.__agent_session,
                self.__work,
                # Last: it wires itself on the services above.
                self.__notification,
            ]

        def wire_services(self, dependencies: IEngine.Services | None = None) -> None:
            """
            Wire the loaded services with references to the full set of engine services.

            This method iterates over all loaded engine services. For each service that implements
            the ServicesAware interface, it calls `set_services(self)` so that the service instance
            can access other engine services as needed. This ensures proper wiring and cross-service
            referencing, especially for services that depend on other services (such as bus, triple store, etc.).
            """
            for service in self.all:
                if service is None:
                    continue
                if isinstance(service, ServicesAware):
                    service.set_services(
                        dependencies if dependencies is not None else self
                    )

    __services: Services
    __modules: dict[str, BaseModule]

    @property
    def services(self) -> Services:
        return self.__services

    @property
    def modules(self) -> dict[str, BaseModule]:
        return self.__modules

    def workflow(
        self,
        module_id: str,
        name: str,
        *,
        input_type: Any = None,
        output_type: Any = None,
    ) -> Any:
        """A proxy for the workflow ``name`` of any module (``Engine`` implements it)."""
        raise NotImplementedError("This engine does not run workflows")

    def job_owners(self) -> dict[str, object]:
        """What this engine hosts jobs for, keyed by owner id: its modules here;
        ``Engine`` adds the kernel owners."""
        return dict(self.modules)
