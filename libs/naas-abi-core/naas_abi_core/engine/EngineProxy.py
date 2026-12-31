from __future__ import annotations

from threading import Lock
from typing import TYPE_CHECKING, Any

from naas_abi_core.engine.engine_configuration.EngineConfiguration import (
    ApiConfiguration,
)
from naas_abi_core.engine.IEngine import IEngine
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
from naas_abi_core.services.notification.NotificationService import (
    NotificationService,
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
    from naas_abi_core.module.Module import BaseModule, ModuleDependencies
    from naas_abi_core.services.agent_session.AgentSessionPorts import AgentSessions
    from naas_abi_core.services.work.WorkPorts import Work


class ServicesProxy:
    __engine: IEngine
    __module_name: str
    __module_dependencies: ModuleDependencies
    __unlocked: bool

    def __init__(
        self,
        engine: IEngine,
        module_name: str,
        module_dependencies: ModuleDependencies,
        unlocked: bool = False,
    ):
        self.__engine = engine
        self.__module_name = module_name
        self.__module_dependencies = module_dependencies
        self.__unlocked = unlocked
        self.__document_source: DocumentService | None = None
        self.__document_view: DocumentService | None = None
        self.__document_lock = Lock()

    # def __accessible_services(self) -> List[Any]:
    #     engine_services = {
    #         type(service): service for service in self.__engine.services.all
    #     }

    #     for service_type in self.__module_dependencies.services:
    #         assert service_type in engine_services, (
    #             f"Service {service_type} not found in engine services"
    #         )

    #     return [
    #         service
    #         for service in engine_services.values()
    #         if type(service) in self.__module_dependencies.services
    #     ]

    def __ensure_access(self, service_type: type) -> None:
        if self.__unlocked:
            return

        if service_type not in self.__module_dependencies.services:
            raise ValueError(
                f"Module {self.__module_name} does not have access to {service_type}"
            )

    @property
    def object_storage(self) -> ObjectStorageService:
        self.__ensure_access(ObjectStorageService)

        return self.__engine.services.object_storage

    @property
    def dataset(self) -> DatasetService:
        self.__ensure_access(DatasetService)

        return self.__engine.services.dataset

    def dataset_available(self) -> bool:
        if (
            not self.__unlocked
            and DatasetService not in self.__module_dependencies.services
        ):
            return False
        return self.__engine.services.dataset_available()

    @property
    def document(self) -> DocumentService:
        self.__ensure_access(DocumentService)
        with self.__document_lock:
            source = self.__engine.services.document
            if source is not self.__document_source:
                self.__document_view = source._for_namespace(self.__module_name)
                self.__document_source = source
            assert self.__document_view is not None
            return self.__document_view

    def document_available(self) -> bool:
        if (
            not self.__unlocked
            and DocumentService not in self.__module_dependencies.services
        ):
            return False
        return self.__engine.services.document_available()

    @property
    def triple_store(self) -> TripleStoreService:
        self.__ensure_access(TripleStoreService)

        return self.__engine.services.triple_store

    @property
    def triple_store_snapshot(self) -> Any:
        """``TripleStoreSnapshotService``: for a module that declares both the
        triple store and object storage."""
        self.__ensure_access(TripleStoreService)
        self.__ensure_access(ObjectStorageService)
        return self.__engine.services.triple_store_snapshot

    def triple_store_snapshot_available(self) -> bool:
        if not self.__unlocked and not {
            TripleStoreService,
            ObjectStorageService,
        } <= set(self.__module_dependencies.services):
            return False
        return self.__engine.services.triple_store_snapshot_available()

    @property
    def vector_store(self) -> VectorStoreService:
        self.__ensure_access(VectorStoreService)

        return self.__engine.services.vector_store

    def vector_store_available(self) -> bool:
        if (
            not self.__unlocked
            and VectorStoreService not in self.__module_dependencies.services
        ):
            return False
        return self.__engine.services.vector_store_available()

    @property
    def secret(self) -> Secret:
        self.__ensure_access(Secret)

        return self.__engine.services.secret

    @property
    def bus(self) -> BusService:
        self.__ensure_access(BusService)

        return self.__engine.services.bus

    def bus_available(self) -> bool:
        if (
            not self.__unlocked
            and BusService not in self.__module_dependencies.services
        ):
            return False
        return self.__engine.services.bus_available()

    @property
    def kv(self) -> KeyValueService:
        self.__ensure_access(KeyValueService)

        return self.__engine.services.kv

    def kv_available(self) -> bool:
        if (
            not self.__unlocked
            and KeyValueService not in self.__module_dependencies.services
        ):
            return False
        return self.__engine.services.kv_available()

    @property
    def email(self) -> EmailService:
        self.__ensure_access(EmailService)

        return self.__engine.services.email

    @property
    def cache(self) -> CacheService:
        self.__ensure_access(CacheService)

        return self.__engine.services.cache

    @property
    def activity_log(self) -> ActivityLogService:
        self.__ensure_access(ActivityLogService)

        return self.__engine.services.activity_log

    def activity_log_available(self) -> bool:
        if (
            not self.__unlocked
            and ActivityLogService not in self.__module_dependencies.services
        ):
            return False
        return self.__engine.services.activity_log_available()

    @property
    def events(self) -> EventService:
        self.__ensure_access(EventService)

        return self.__engine.services.events

    def events_available(self) -> bool:
        if (
            not self.__unlocked
            and EventService not in self.__module_dependencies.services
        ):
            return False
        return self.__engine.services.events_available()

    @property
    def model_registry(self) -> ModelRegistryService:
        # ModelRegistryService is intentionally exempt from
        # ``__ensure_access`` (see ``engine/context.py`` for the rationale):
        # the registry is a process-wide catalog every consumer should be able
        # to query, both via this proxy and via ``get_default_model_registry``.
        # Restricting it here would force every module that ships a ``models/``
        # directory — or that simply wants to resolve the default chat model —
        # to declare an otherwise-meaningless service dependency.
        return self.__engine.services.model_registry

    def model_registry_available(self) -> bool:
        # No dependency-declaration check on purpose — see ``model_registry``.
        return self.__engine.services.model_registry_available()

    @property
    def coding_environment(self) -> CodingEnvironmentService:
        # Platform service used by the Nexus API resolvers — exempt from the
        # per-module dependency check (like ``model_registry``).
        return self.__engine.services.coding_environment

    @property
    def iam(self) -> IIAMService:
        # A kernel service every module may ask, with no dependency declaration:
        # it answers for the caller's own CallContext and authorizes its own
        # operations, so reaching it grants nothing.
        return self.__engine.services.iam

    def iam_available(self) -> bool:
        return self.__engine.services.iam_available()

    @property
    def identity(self) -> IIdentityService:
        # A kernel service like IAM: no dependency declaration, and it
        # authorizes every operation for the caller's own CallContext.
        return self.__engine.services.identity

    def identity_available(self) -> bool:
        return self.__engine.services.identity_available()

    @property
    def agent_session(self) -> AgentSessions:
        # A kernel service like IAM: no dependency declaration, and it
        # authorizes every operation for the caller's own CallContext. The
        # Nexus routes reach it here (off unless ``services.agent_session``).
        return self.__engine.services.agent_session

    def agent_session_available(self) -> bool:
        return self.__engine.services.agent_session_available()

    @property
    def work(self) -> Work:
        # A kernel service like IAM: no dependency declaration, and it
        # authorizes every operation for the caller's own CallContext (off
        # unless ``services.work``).
        return self.__engine.services.work

    def work_available(self) -> bool:
        return self.__engine.services.work_available()

    @property
    def document_admin(self) -> DocumentService:
        """The engine's document root: ``namespaces()`` and ``for_namespace(ns)``.

        Platform administration across module namespaces, for the unlocked proxy
        (the platform module) only: in process a module has no identity of its
        own, so the code keeps other modules to their namespace-bound
        ``document``. IAM still authorizes every call for its caller.
        """
        if not self.__unlocked:
            raise PermissionError(
                f"Module {self.__module_name} is not the platform module: "
                "document administration needs the unlocked engine proxy"
            )
        return self.__engine.services.document

    @property
    def source_control(self) -> SourceControlService:
        # Platform service used by the Nexus API resolvers — exempt from the
        # per-module dependency check (like ``model_registry``).
        return self.__engine.services.source_control

    def source_control_available(self) -> bool:
        return self.__engine.services.source_control_available()

    @property
    def notification(self) -> INotificationDomain:
        self.__ensure_access(NotificationService)
        return self.__engine.services.notification

    def notification_available(self) -> bool:
        if (
            not self.__unlocked
            and NotificationService not in self.__module_dependencies.services
        ):
            return False
        return self.__engine.services.notification_available()


class EngineProxy:
    __engine: IEngine
    __module_name: str
    __module_dependencies: ModuleDependencies
    __unlocked: bool

    __services_proxy: ServicesProxy

    def __init__(
        self,
        engine: IEngine,
        module_name: str,
        module_dependencies: ModuleDependencies,
        unlocked: bool = False,
    ):
        self.__engine = engine
        self.__module_name = module_name
        self.__module_dependencies = module_dependencies
        self.__unlocked = unlocked
        self.__services_proxy = ServicesProxy(
            engine,
            module_name,
            module_dependencies,
            unlocked=unlocked,
        )

    @property
    def modules(self) -> dict[str, BaseModule]:
        if self.__unlocked:
            return {
                module_name: module
                for module_name, module in self.__engine.modules.items()
                if module_name != self.__module_name
            }

        _modules = {}

        for module in self.__module_dependencies.modules:
            is_soft = module.endswith("#soft")
            module = module.replace("#soft", "")
            if module not in self.__engine.modules and is_soft:
                continue
            _modules[module] = self.__engine.modules[module]

        return _modules

    @property
    def services(self) -> ServicesProxy:
        return self.__services_proxy

    def get_workflow(
        self,
        module_id: str,
        name: str,
        *,
        input_type: Any = None,
        output_type: Any = None,
    ) -> Any:
        """The workflow ``name`` of another module, engine or remote, in NATS mode:
        ``start(input)`` returns a run (``status``, ``wait``, ``result``, ``steps``,
        ``cancel``) and ``run(input)`` its output; both are awaitable from any loop.

        The module must be one of this module's declared dependencies (a remote
        module is declared with the ``#soft`` suffix, which the engine does not
        require to be enabled here). For an engine module, ``engine.modules[id]
        .get_workflow(name)`` is the same call through the module itself.
        """
        declared = {m.replace("#soft", "") for m in self.__module_dependencies.modules}
        if not self.__unlocked and module_id not in declared:
            raise PermissionError(
                f"Module {self.__module_name} did not declare module dependency: "
                f"{module_id}"
            )
        return self.__engine.workflow(
            module_id, name, input_type=input_type, output_type=output_type
        )

    def configure_notifications(
        self,
        *,
        gate: Any = None,
        base_url: str | None = None,
        vapid_subject: str | None = None,
    ) -> bool:
        """``Engine.configure_notifications``, for the unlocked proxy (the
        platform module, Nexus) only."""
        if not self.__unlocked:
            raise PermissionError(
                f"Module {self.__module_name} is not the platform module: "
                "configuring notifications needs the unlocked engine proxy"
            )
        configure = getattr(self.__engine, "configure_notifications", None)
        if configure is None:
            return False
        return configure(gate=gate, base_url=base_url, vapid_subject=vapid_subject)

    def register_git_token_uses(self, name: str, uses: Any) -> None:
        """``Engine.register_git_token_uses``, for the unlocked proxy (the platform
        module, Nexus) only."""
        if not self.__unlocked:
            raise PermissionError(
                f"Module {self.__module_name} is not the platform module: "
                "naming the git tokens in use needs the unlocked engine proxy"
            )
        register = getattr(self.__engine, "register_git_token_uses", None)
        if register is not None:
            register(name, uses)

    def job_owners(self) -> dict[str, object]:
        """``Engine.job_owners``: the modules and the kernel job owners, for the
        unlocked proxy (the platform module's Jobs tab) only."""
        if not self.__unlocked:
            raise PermissionError(
                f"Module {self.__module_name} is not the platform module: "
                "listing the engine's job owners needs the unlocked engine proxy"
            )
        return self.__engine.job_owners()

    def service_credentials(self, name: str = "engine", audience: str | None = None):
        """``Engine.service_credentials``: the tokens of the engine's service
        accounts (``api`` for Nexus), for the unlocked proxy (the platform
        module) only. A module holds none of the engine's identities."""
        if not self.__unlocked:
            raise PermissionError(
                f"Module {self.__module_name} is not the platform module: "
                "the engine's service credentials need the unlocked engine proxy"
            )
        return self.__engine.service_credentials(name, audience)  # type: ignore[attr-defined]

    @property
    def configuration(self):
        configuration = getattr(self.__engine, "configuration", None)
        if configuration is None:
            raise RuntimeError("Engine configuration is not available")
        return configuration

    @property
    def api_configuration(self) -> ApiConfiguration:
        configuration = self.configuration
        if not hasattr(configuration, "api"):
            raise RuntimeError("Engine configuration API is not available")
        return configuration.api
