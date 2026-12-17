"""F7: no file builds or describes a URL that carries a credential as a
``?token=`` query parameter (a URL ends in access logs, browser history and
Referer headers). The engine's shared key and its invocation routes are gone
(#1354); these texts once described them.
"""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ONTOLOGY = ROOT / "libs/naas-abi/naas_abi/apps/nexus/ontology"
FILES = (
    ONTOLOGY / "scripts/generate_all_processes.py",
    ONTOLOGY / "processes/provider_integration/abi_server_streaming_process.ttl",
    ONTOLOGY / "research/PROVIDER_ADAPTER_ARCHITECTURE.md",
)


def test_no_file_puts_a_credential_in_a_query_parameter() -> None:
    for path in FILES:
        text = path.read_text(encoding="utf-8")
        assert "stream-completion?token=" not in text, path
        assert "query parameter ?token=" not in text, path
