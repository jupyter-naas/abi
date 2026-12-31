from __future__ import annotations

from unittest.mock import MagicMock

import pytest
from naas_abi_core.engine.EngineProxy import EngineProxy
from naas_abi_core.engine.IEngine import IEngine
from naas_abi_core.module.Module import ModuleDependencies
from naas_abi_core.services.email.EmailPorts import EmailAttachment, IEmailAdapter
from naas_abi_core.services.email.EmailService import EmailService
from naas_abi_core.services.model_registry.ModelRegistryService import (
    ModelRegistryService,
)


class _DummyEmailAdapter(IEmailAdapter):
    def send(
        self,
        *,
        to_email: str | None = None,
        subject: str,
        text_body: str,
        html_body: str | None = None,
        from_email: str,
        from_name: str | None = None,
        reply_to: str | None = None,
        attachments: list[EmailAttachment] | None = None,
        to_emails: list[str] | str | None = None,
        cc_emails: list[str] | str | None = None,
    ) -> None:
        return None


class _DummyEngine:
    def __init__(self, services: IEngine.Services) -> None:
        self.services = services
        self.modules: dict[str, object] = {}
        self.configuration = type("Cfg", (), {"default_agent": "core CoreAgent"})()


def test_engine_proxy_services_exposes_email_service():
    email_service = EmailService(_DummyEmailAdapter())
    engine = _DummyEngine(services=IEngine.Services(email=email_service))

    proxy = EngineProxy(
        engine=engine,
        module_name="test_module",
        module_dependencies=ModuleDependencies(modules=[], services=[EmailService]),
    )

    assert proxy.services.email is email_service
    assert proxy.configuration.default_agent == "core CoreAgent"


def test_engine_proxy_services_denies_email_service_when_not_allowed():
    email_service = EmailService(_DummyEmailAdapter())
    engine = _DummyEngine(services=IEngine.Services(email=email_service))

    proxy = EngineProxy(
        engine=engine,
        module_name="test_module",
        module_dependencies=ModuleDependencies(modules=[], services=[]),
    )

    with pytest.raises(ValueError, match="does not have access"):
        _ = proxy.services.email


def test_engine_proxy_grants_model_registry_without_declared_dependency():
    """ModelRegistryService is intentionally exempt from access control:
    the registry is a process-wide catalog, and any module can read or write
    to it (publish models, resolve defaults) without declaring it as a
    service dependency. See ``engine/context.py`` for the rationale."""
    registry = ModelRegistryService()
    engine = _DummyEngine(services=IEngine.Services(model_registry=registry))

    proxy = EngineProxy(
        engine=engine,
        module_name="test_module",
        module_dependencies=ModuleDependencies(modules=[], services=[]),
    )

    assert proxy.services.model_registry_available() is True
    assert proxy.services.model_registry is registry


def test_engine_proxy_model_registry_available_false_when_engine_lacks_registry():
    """The availability check still honors engine-level absence — it's only
    the dependency-declaration gate that we dropped."""
    engine = _DummyEngine(services=IEngine.Services())

    proxy = EngineProxy(
        engine=engine,
        module_name="test_module",
        module_dependencies=ModuleDependencies(modules=[], services=[]),
    )

    assert proxy.services.model_registry_available() is False


def test_engine_proxy_source_control_available_follows_the_engine():
    from unittest.mock import MagicMock

    from naas_abi_core.services.source_control.SourceControlService import (
        SourceControlService,
    )

    forge = SourceControlService(adapter=MagicMock())
    for services, available in (
        (IEngine.Services(source_control=forge), True),
        (IEngine.Services(), False),
    ):
        proxy = EngineProxy(
            engine=_DummyEngine(services=services),
            module_name="test_module",
            module_dependencies=ModuleDependencies(modules=[], services=[]),
        )
        assert proxy.services.source_control_available() is available


def test_engine_proxy_services_exposes_dataset_service():
    from unittest.mock import MagicMock

    from naas_abi_core.services.dataset.DatasetService import DatasetService

    dataset_service = DatasetService(adapter=MagicMock())
    engine = _DummyEngine(services=IEngine.Services(dataset=dataset_service))

    proxy = EngineProxy(
        engine=engine,
        module_name="test_module",
        module_dependencies=ModuleDependencies(modules=[], services=[DatasetService]),
    )

    assert proxy.services.dataset is dataset_service
    assert proxy.services.dataset_available() is True


def test_engine_proxy_services_denies_dataset_service_when_not_allowed():
    from unittest.mock import MagicMock

    from naas_abi_core.services.dataset.DatasetService import DatasetService

    dataset_service = DatasetService(adapter=MagicMock())
    engine = _DummyEngine(services=IEngine.Services(dataset=dataset_service))

    proxy = EngineProxy(
        engine=engine,
        module_name="test_module",
        module_dependencies=ModuleDependencies(modules=[], services=[]),
    )

    assert proxy.services.dataset_available() is False
    with pytest.raises(ValueError, match="does not have access"):
        _ = proxy.services.dataset


def test_engine_proxy_vector_store_available_follows_the_module_and_the_engine():
    from unittest.mock import MagicMock

    from naas_abi_core.services.vector_store.VectorStoreService import (
        VectorStoreService,
    )

    store = VectorStoreService(adapter=MagicMock())
    allowed = ModuleDependencies(modules=[], services=[VectorStoreService])

    with_store = EngineProxy(
        engine=_DummyEngine(services=IEngine.Services(vector_store=store)),
        module_name="test_module",
        module_dependencies=allowed,
    )
    assert with_store.services.vector_store_available() is True
    assert with_store.services.vector_store is store

    without_store = EngineProxy(
        engine=_DummyEngine(services=IEngine.Services()),
        module_name="test_module",
        module_dependencies=allowed,
    )
    assert without_store.services.vector_store_available() is False

    not_declared = EngineProxy(
        engine=_DummyEngine(services=IEngine.Services(vector_store=store)),
        module_name="test_module",
        module_dependencies=ModuleDependencies(modules=[], services=[]),
    )
    assert not_declared.services.vector_store_available() is False


def test_engine_proxy_services_exposes_document_service_scoped_to_module():
    from unittest.mock import MagicMock

    from naas_abi_core.services.document.DocumentPort import IDocumentAdapter
    from naas_abi_core.services.document.DocumentService import DocumentService

    root = DocumentService._for_engine(MagicMock(spec=IDocumentAdapter))
    engine = _DummyEngine(services=IEngine.Services(document=root))

    proxy = EngineProxy(
        engine=engine,
        module_name="test_module",
        module_dependencies=ModuleDependencies(modules=[], services=[DocumentService]),
    )

    assert proxy.services.document_available() is True
    assert proxy.services.document.namespace == "test_module"


def test_engine_proxy_services_denies_document_service_when_not_allowed():
    from unittest.mock import MagicMock

    from naas_abi_core.services.document.DocumentPort import IDocumentAdapter
    from naas_abi_core.services.document.DocumentService import DocumentService

    root = DocumentService._for_engine(MagicMock(spec=IDocumentAdapter))
    engine = _DummyEngine(services=IEngine.Services(document=root))

    proxy = EngineProxy(
        engine=engine,
        module_name="test_module",
        module_dependencies=ModuleDependencies(modules=[], services=[]),
    )

    assert proxy.services.document_available() is False
    with pytest.raises(ValueError, match="does not have access"):
        _ = proxy.services.document


def test_unlocked_proxy_reaches_the_document_root_for_administration():
    from unittest.mock import MagicMock

    from naas_abi_core.services.document.DocumentPort import IDocumentAdapter
    from naas_abi_core.services.document.DocumentService import DocumentService

    backend = MagicMock(spec=IDocumentAdapter)
    backend.namespaces.return_value = ["acme.module", "naas_abi"]
    root = DocumentService._for_engine(backend)
    engine = _DummyEngine(services=IEngine.Services(document=root))
    proxy = EngineProxy(
        engine=engine,
        module_name="naas_abi",
        module_dependencies=ModuleDependencies(modules=[], services=[]),
        unlocked=True,
    )

    admin = proxy.services.document_admin

    assert admin.namespaces() == ["acme.module", "naas_abi"]
    assert admin.for_namespace("acme.module").namespace == "acme.module"


def test_the_platform_proxy_lists_every_job_owner_of_the_engine():
    engine = _DummyEngine(services=IEngine.Services())
    engine.job_owners = lambda: {"naas_abi_core.agent_memory": "owner"}  # type: ignore[attr-defined]
    platform = EngineProxy(
        engine=engine,
        module_name="naas_abi",
        module_dependencies=ModuleDependencies(modules=[], services=[]),
        unlocked=True,
    )
    module = EngineProxy(
        engine=engine,
        module_name="acme.module",
        module_dependencies=ModuleDependencies(modules=[], services=[]),
    )

    assert platform.job_owners() == {"naas_abi_core.agent_memory": "owner"}
    with pytest.raises(PermissionError, match="platform"):
        module.job_owners()


def test_locked_proxies_cannot_reach_the_document_root():
    from unittest.mock import MagicMock

    from naas_abi_core.services.document.DocumentPort import IDocumentAdapter
    from naas_abi_core.services.document.DocumentService import DocumentService

    backend = MagicMock(spec=IDocumentAdapter)
    root = DocumentService._for_engine(backend)
    engine = _DummyEngine(services=IEngine.Services(document=root))
    proxy = EngineProxy(
        engine=engine,
        module_name="acme.module",
        module_dependencies=ModuleDependencies(modules=[], services=[DocumentService]),
    )

    with pytest.raises(PermissionError, match="platform"):
        _ = proxy.services.document_admin
    # The module's own scoped view is unaffected.
    assert proxy.services.document.namespace == "acme.module"
    backend.namespaces.assert_not_called()


def test_the_document_root_answers_each_caller_with_what_iam_allows():
    from unittest.mock import MagicMock

    from naas_abi_core.engine.call_context import (
        ANONYMOUS,
        CallContext,
        service_account,
        use_call_context,
    )
    from naas_abi_core.services.document.DocumentPort import IDocumentAdapter
    from naas_abi_core.services.document.DocumentService import DocumentService
    from naas_abi_core.services.document.iam_catalog import CATALOG
    from naas_abi_core.services.iam.adapters.secondary.IAMStoreMemory import (
        IAMStoreMemory,
    )
    from naas_abi_core.services.iam.enforcement import internal_call
    from naas_abi_core.services.iam.IAMService import IAMService

    iam = IAMService(IAMStoreMemory())
    iam.bootstrap()
    with internal_call():
        iam.register_catalog(CATALOG)
    backend = MagicMock(spec=IDocumentAdapter)
    backend.namespaces.return_value = ["acme.module", "idp", "naas_abi"]
    root = DocumentService._for_engine(backend)
    root.set_services(IEngine.Services(document=root, iam=iam))
    engine = _DummyEngine(services=IEngine.Services(document=root, iam=iam))
    proxy = EngineProxy(
        engine=engine,
        module_name="naas_abi",
        module_dependencies=ModuleDependencies(modules=[], services=[]),
        unlocked=True,
    )

    # The platform proxy holds the root; IAM decides, for whoever calls.
    with use_call_context(CallContext(principal=service_account("idp"))):
        assert proxy.services.document_admin.namespaces() == ["idp"]
    # Allowed everything else, the engine still never sees a sealed namespace.
    with use_call_context(CallContext(principal=service_account("engine"))):
        assert proxy.services.document_admin.namespaces() == [
            "acme.module",
            "naas_abi",
        ]
    with use_call_context(ANONYMOUS):
        assert proxy.services.document_admin.namespaces() == []
    # A caller IAM holds nothing for (a module without an approved manifest)
    # sees no namespace at all.
    with use_call_context(CallContext(principal=service_account("acme.module"))):
        assert proxy.services.document_admin.namespaces() == []


def test_engine_proxy_document_view_is_cached_and_rebound_when_root_changes():
    """The scoped per-module DocumentService view is expensive to recreate
    (it binds a namespace), so it must be cached across repeated access and
    only rebuilt if the engine swaps in a different root document service."""
    from unittest.mock import MagicMock

    from naas_abi_core.services.document.DocumentPort import IDocumentAdapter
    from naas_abi_core.services.document.DocumentService import DocumentService

    root = DocumentService._for_engine(MagicMock(spec=IDocumentAdapter))
    engine = _DummyEngine(services=IEngine.Services(document=root))

    proxy = EngineProxy(
        engine=engine,
        module_name="test_module",
        module_dependencies=ModuleDependencies(modules=[], services=[DocumentService]),
    )

    first = proxy.services.document
    assert proxy.services.document is first

    other_root = DocumentService._for_engine(MagicMock(spec=IDocumentAdapter))
    engine.services = IEngine.Services(document=other_root)

    second = proxy.services.document
    assert second is not first
    assert second.namespace == "test_module"


def test_engine_proxy_document_view_cache_is_thread_safe_under_contention():
    """Concurrent readers of the same unchanged root must be serialized by
    the cache lock so the expensive namespace-bound view is built once,
    with every caller observing the same cached instance afterward."""
    from threading import Barrier, Lock, Thread
    from time import sleep
    from unittest.mock import MagicMock, patch

    from naas_abi_core.services.document.DocumentPort import IDocumentAdapter
    from naas_abi_core.services.document.DocumentService import DocumentService

    root = DocumentService._for_engine(MagicMock(spec=IDocumentAdapter))
    engine = _DummyEngine(services=IEngine.Services(document=root))

    proxy = EngineProxy(
        engine=engine,
        module_name="test_module",
        module_dependencies=ModuleDependencies(modules=[], services=[DocumentService]),
    )

    original = DocumentService._for_namespace
    call_count = 0
    count_lock = Lock()

    def slow_for_namespace(self, namespace):
        nonlocal call_count
        with count_lock:
            call_count += 1
        # Widens the race window a missing/broken lock would need to fail.
        sleep(0.05)
        return original(self, namespace)

    thread_count = 16
    barrier = Barrier(thread_count)
    results: list[DocumentService] = []
    errors: list[BaseException] = []
    results_lock = Lock()

    def access() -> None:
        try:
            barrier.wait(timeout=5)
            view = proxy.services.document
            with results_lock:
                results.append(view)
        except BaseException as exc:  # noqa: BLE001 - surfaced via errors below
            with results_lock:
                errors.append(exc)

    with patch.object(DocumentService, "_for_namespace", slow_for_namespace):
        threads = [Thread(target=access) for _ in range(thread_count)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=5)

    assert not errors
    assert len(results) == thread_count
    assert len({id(view) for view in results}) == 1
    assert call_count == 1
    assert results[0].namespace == "test_module"


def test_engine_proxy_grants_identity_without_declared_dependency():
    """Like IAM, identity is a kernel service that authorizes its own calls:
    Nexus reads it through the proxy with no dependency declaration."""
    identity = object()
    engine = _DummyEngine(services=IEngine.Services(identity=identity))  # type: ignore[arg-type]

    proxy = EngineProxy(
        engine=engine,
        module_name="test_module",
        module_dependencies=ModuleDependencies(modules=[], services=[]),
    )

    assert proxy.services.identity_available()
    assert proxy.services.identity is identity
    assert not EngineProxy(
        engine=_DummyEngine(services=IEngine.Services()),
        module_name="test_module",
        module_dependencies=ModuleDependencies(modules=[], services=[]),
    ).services.identity_available()


def test_engine_proxy_grants_agent_session_without_declared_dependency():
    """Like IAM, agent sessions authorize their own calls: the Nexus routes
    read the service through the proxy with no dependency declaration."""
    sessions = object()
    engine = _DummyEngine(services=IEngine.Services(agent_session=sessions))  # type: ignore[arg-type]

    proxy = EngineProxy(
        engine=engine,
        module_name="test_module",
        module_dependencies=ModuleDependencies(modules=[], services=[]),
    )

    assert proxy.services.agent_session_available()
    assert proxy.services.agent_session is sessions
    assert not EngineProxy(
        engine=_DummyEngine(services=IEngine.Services()),
        module_name="test_module",
        module_dependencies=ModuleDependencies(modules=[], services=[]),
    ).services.agent_session_available()


def test_only_the_unlocked_proxy_names_the_git_tokens_in_use():
    engine = MagicMock()
    deps = ModuleDependencies(modules=[], services=[])
    uses = object()
    locked = EngineProxy(engine=engine, module_name="m", module_dependencies=deps)
    with pytest.raises(PermissionError, match="not the platform module"):
        locked.register_git_token_uses("m", uses)
    engine.register_git_token_uses.assert_not_called()
    unlocked = EngineProxy(
        engine=engine, module_name="naas_abi", module_dependencies=deps, unlocked=True
    )
    unlocked.register_git_token_uses("nexus", uses)
    engine.register_git_token_uses.assert_called_once_with("nexus", uses)


def test_only_the_unlocked_proxy_reaches_the_engines_service_credentials():
    """Nexus signs its own NATS calls as ``api`` through the platform module's
    proxy; any other module holds none of the engine's identities."""
    engine = _DummyEngine(services=IEngine.Services())
    asked: list = []
    engine.service_credentials = lambda name, audience=None: (
        asked.append(  # type: ignore[attr-defined]
            (name, audience)
        )
        or "credentials"
    )
    deps = ModuleDependencies(modules=[], services=[])

    unlocked = EngineProxy(
        engine=engine, module_name="naas_abi", module_dependencies=deps, unlocked=True
    )
    assert unlocked.service_credentials("api", "abi:host:x") == "credentials"
    assert asked == [("api", "abi:host:x")]
    with pytest.raises(PermissionError):
        EngineProxy(
            engine=engine, module_name="other", module_dependencies=deps
        ).service_credentials("api")


def test_engine_proxy_reports_the_bus_and_the_key_value_store():
    """#1888: Nexus's coordination asks a module's proxy whether the engine has a
    bus and a key-value store before it shares caches and limits across processes."""
    from unittest.mock import MagicMock

    from naas_abi_core.services.bus.BusService import BusService
    from naas_abi_core.services.keyvalue.KeyValueService import KeyValueService

    bus = BusService(MagicMock())
    kv = KeyValueService(MagicMock())
    engine = _DummyEngine(services=IEngine.Services(bus=bus, kv=kv))

    declared = EngineProxy(
        engine=engine,
        module_name="test_module",
        module_dependencies=ModuleDependencies(
            modules=[], services=[BusService, KeyValueService]
        ),
    )
    assert declared.services.bus_available() is True
    assert declared.services.kv_available() is True
    assert declared.services.bus is bus
    assert declared.services.kv is kv

    undeclared = EngineProxy(
        engine=engine,
        module_name="test_module",
        module_dependencies=ModuleDependencies(modules=[], services=[]),
    )
    assert undeclared.services.bus_available() is False
    assert undeclared.services.kv_available() is False

    unlocked = EngineProxy(
        engine=engine,
        module_name="test_module",
        module_dependencies=ModuleDependencies(modules=[], services=[]),
        unlocked=True,
    )
    assert unlocked.services.bus_available() is True
    assert unlocked.services.kv_available() is True

    absent = EngineProxy(
        engine=_DummyEngine(services=IEngine.Services()),
        module_name="test_module",
        module_dependencies=ModuleDependencies(
            modules=[], services=[BusService, KeyValueService]
        ),
    )
    assert absent.services.bus_available() is False
    assert absent.services.kv_available() is False
