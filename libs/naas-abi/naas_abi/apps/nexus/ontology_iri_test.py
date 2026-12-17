import pytest
from naas_abi.apps.nexus.ontology_iri import (
    DEFAULT_ONTOLOGY_NAMESPACE,
    InvalidDomainError,
    InvalidGraphSlugError,
    InvalidOntologyNameError,
    ReservedOntologyNameError,
    graph_iri,
    graph_namespace,
    graph_slug,
    join_iri,
    normalize_domain,
    ontology_iri,
    ontology_name,
    ontology_namespace,
)

NS = "https://ontology.example.org/"


class TestOntologyNamespace:
    def test_a_domain_alone_gives_the_ontology_subdomain(self) -> None:
        assert ontology_namespace("example.org") == NS

    def test_an_explicit_base_uri_wins_over_the_domain(self) -> None:
        assert (
            ontology_namespace("example.org", "https://kg.acme.example/")
            == "https://kg.acme.example/"
        )

    def test_with_neither_the_default_stays(self) -> None:
        assert ontology_namespace() == DEFAULT_ONTOLOGY_NAMESPACE
        assert ontology_namespace(None, "  ") == DEFAULT_ONTOLOGY_NAMESPACE
        assert DEFAULT_ONTOLOGY_NAMESPACE == "http://ontology.naas.ai/"

    def test_an_explicit_base_ends_with_exactly_one_slash(self) -> None:
        assert (
            ontology_namespace(None, "https://kg.acme.example")
            == "https://kg.acme.example/"
        )
        assert (
            ontology_namespace(None, "https://kg.acme.example//")
            == "https://kg.acme.example/"
        )

    def test_a_hash_namespace_is_kept(self) -> None:
        assert ontology_namespace(None, "https://kg.acme.example/onto#") == (
            "https://kg.acme.example/onto#"
        )


class TestNormalizeDomain:
    def test_the_domain_is_trimmed_and_lowercased(self) -> None:
        assert normalize_domain("  Example.ORG. ") == "example.org"

    def test_an_empty_domain_is_none(self) -> None:
        assert normalize_domain(None) is None
        assert normalize_domain("  ") is None

    @pytest.mark.parametrize(
        "domain",
        [
            "https://example.org",
            "example.org/path",
            "exa mple.org",
            "-acme.org",
            "a..b",
        ],
    )
    def test_a_domain_that_is_not_a_host_name_is_refused(self, domain: str) -> None:
        with pytest.raises(InvalidDomainError):
            normalize_domain(domain)


class TestJoinIri:
    @pytest.mark.parametrize("namespace", [NS, NS.rstrip("/"), NS + "/"])
    def test_joins_with_exactly_one_slash(self, namespace: str) -> None:
        assert join_iri(namespace, "graph", "my-graph") == NS + "graph/my-graph"
        assert join_iri(namespace, "/graph/", "/my-graph") == NS + "graph/my-graph"

    def test_without_segments_it_is_the_namespace(self) -> None:
        assert join_iri(NS.rstrip("/")) == NS

    def test_an_empty_segment_is_refused(self) -> None:
        with pytest.raises(ValueError):
            join_iri(NS, "graph", " / ")


class TestGraphIri:
    def test_the_graphs_namespace(self) -> None:
        assert graph_namespace(NS) == NS + "graph/"
        assert graph_namespace(NS.rstrip("/")) == NS + "graph/"

    def test_a_graph_is_under_graph(self) -> None:
        assert (
            graph_iri(NS, "my-graph") == "https://ontology.example.org/graph/my-graph"
        )
        assert graph_iri(NS.rstrip("/"), "my-graph") == NS + "graph/my-graph"

    @pytest.mark.parametrize(
        "slug", ["", "My Graph", "my/graph", "-graph", "graph-", "été"]
    )
    def test_a_slug_that_is_not_one_is_refused(self, slug: str) -> None:
        with pytest.raises(InvalidGraphSlugError):
            graph_iri(NS, slug)

    def test_a_label_gives_its_slug(self) -> None:
        assert graph_slug("  My Sales  Graph! ") == "my-sales-graph"
        assert graph_slug("Été 2026") == "ete-2026"
        assert graph_slug("!!!") == ""


class TestOntologyIri:
    @pytest.mark.parametrize(
        ("name", "expected"),
        [
            ("MyOntology", "MyOntology"),
            ("my ontology", "MyOntology"),
            ("my-sales_ontology", "MySalesOntology"),
            ("myOntology", "MyOntology"),
            ("Café 2026", "Cafe2026"),
        ],
    )
    def test_the_name_is_pascal_case(self, name: str, expected: str) -> None:
        assert ontology_name(name) == expected
        assert ontology_iri(NS, name) == NS + expected

    def test_joins_with_exactly_one_slash(self) -> None:
        assert ontology_iri(NS.rstrip("/"), "MyOntology") == (
            "https://ontology.example.org/MyOntology"
        )

    @pytest.mark.parametrize("name", ["Graph", "graph", "GRAPH"])
    def test_graph_is_reserved(self, name: str) -> None:
        with pytest.raises(ReservedOntologyNameError):
            ontology_iri(NS, name)

    def test_the_reserved_name_is_an_invalid_name(self) -> None:
        assert issubclass(ReservedOntologyNameError, InvalidOntologyNameError)

    @pytest.mark.parametrize("name", ["", "  ", "!!!", "2026 Sales"])
    def test_a_name_without_a_leading_letter_is_refused(self, name: str) -> None:
        with pytest.raises(InvalidOntologyNameError):
            ontology_name(name)
