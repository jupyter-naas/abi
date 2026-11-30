"""F7: the deployment key (ABI_API_KEY) is sent in the Authorization header.

The API refuses it as a ``?token=`` query parameter (a URL ends in access logs,
browser history and Referer headers). Nothing in the repository builds or
describes such a URL any more.
"""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ONTOLOGY = ROOT / "libs/naas-abi/naas_abi/apps/nexus/ontology"
FILES = (
    ROOT / "scripts/publish_remote_agents.py",
    ONTOLOGY / "scripts/generate_all_processes.py",
    ONTOLOGY / "processes/provider_integration/abi_server_streaming_process.ttl",
    ONTOLOGY / "research/PROVIDER_ADAPTER_ARCHITECTURE.md",
)


def test_no_file_puts_the_key_in_a_query_parameter() -> None:
    for path in FILES:
        text = path.read_text(encoding="utf-8")
        assert "stream-completion?token=" not in text, path
        assert "query parameter ?token=" not in text, path


def test_published_remote_agents_send_the_key_in_a_header() -> None:
    script = (ROOT / "scripts/publish_remote_agents.py").read_text(encoding="utf-8")
    assert '"Authorization": f"Bearer {abi_api_key}"' in script
