"""Explorer projections use RDFLib, with optional Fuseki compatibility checks."""

import os
import unittest
from types import SimpleNamespace
from typing import Any, Never, cast
from unittest.mock import AsyncMock, patch

import requests
from naas_abi.apps.nexus.apps.api.app.services.graph.explorer import (
    catalog,
    catalog_update_dates,
    graph_class_links,
    graph_snapshot,
    instances,
    neighbors,
    network,
    overview,
    resolve_graphs,
    term_definitions,
    term_examples,
    with_owners,
)
from naas_abi.apps.nexus.apps.api.app.services.graph.graph__schema import (
    GraphAccessError,
    GraphInfoData,
    GraphPackData,
    GraphQuerySpecError,
)
from naas_abi_core.services.iam.action_types import permission_iri
from rdflib import OWL, RDF, RDFS, BNode, Dataset, Literal, URIRef

G1, G2, EMPTY, SCHEMA = "urn:g1", "urn:g2", "urn:empty", "urn:schema"
PERSON, EMPLOYEE, ALICE, CAROL = map(
    URIRef, ["urn:Person", "urn:Employee", "urn:Alice", "urn:Carol"]
)


class ExplorerProjectionTest(unittest.TestCase):
    def setUp(self) -> None:
        self.store = Dataset()
        self.packs = [
            GraphPackData(
                role_label="data",
                graphs=[
                    GraphInfoData(id=u, uri=u, label="Same label", role_label="data")
                    for u in [G1, G2, EMPTY]
                ],
            )
        ]
        self.g1 = self.store.graph(URIRef(G1))
        self.g2 = self.store.graph(URIRef(G2))
        for g in (self.g1, self.g2):
            g.add((ALICE, RDF.type, PERSON))
            g.add((ALICE, RDF.type, OWL.NamedIndividual))
            g.add((ALICE, RDFS.label, Literal("Alice")))
        self.g1.add((ALICE, RDF.type, EMPLOYEE))
        self.g1.add((CAROL, RDF.type, PERSON))
        self.g1.add((CAROL, RDFS.label, Literal("")))
        self.g1.add((ALICE, URIRef("urn:knows"), CAROL))
        self.g1.add((PERSON, RDF.type, OWL.Class))
        self.g1.add((BNode(), RDF.type, PERSON))
        schema = self.store.graph(URIRef(SCHEMA))
        schema.add((EMPLOYEE, RDFS.subClassOf, PERSON))
        schema.add((PERSON, RDFS.label, Literal("Person")))

    def summary(self, graphs: list[str] | None = None) -> dict[str, Any]:
        return overview(self.store, self.packs, graphs or [G1, G2, EMPTY], SCHEMA)

    def page(
        self,
        graphs: list[str] | None = None,
        classes: list[str] | None = None,
        search: str = "",
        offset: int = 0,
        limit: int = 50,
    ) -> dict[str, Any]:
        return instances(
            self.store, graphs or [G1, G2], classes or [], search, offset, limit, SCHEMA
        )

    def test_a_page_of_instances_is_a_to_z_by_name(self) -> None:
        store = Dataset()
        for graph, name, label in (
            (G1, "urn:1", "zoe"),
            (G1, "urn:2", "Bob"),
            (G2, "urn:3", "alice"),
            (G1, "urn:unnamed", None),
            (G1, "urn:instant", "2026-12-23T21:21:29"),
        ):
            store.graph(URIRef(graph)).add((URIRef(name), RDF.type, PERSON))
            if label:
                store.graph(URIRef(graph)).add((URIRef(name), RDFS.label, Literal(label)))

        def listed(graphs: list[str], offset: int = 0) -> list[str]:
            page = instances(store, graphs, [str(PERSON)], "", offset, 2, SCHEMA)
            return [item["uri"] for item in page["items"]]

        assert listed([G1]) == ["urn:2", "urn:unnamed"]
        # An instant is named by its date: after the names.
        assert listed([G1], 2) == ["urn:1", "urn:instant"]
        assert listed([G1, G2]) == ["urn:3", "urn:2"]

    def test_a_role_s_permissions_hide_no_one(self) -> None:
        """Hundreds in the graph of who may do what (#2236): the people come first, and a
        page draws the permissions it lists, no other."""
        store = Dataset()
        platform = "http://ontology.naas.ai/graph/platform"
        graph = store.graph(URIRef(platform))
        role = URIRef("urn:a-role")
        granted = [URIRef(permission_iri("cache", f"Get{i}")) for i in range(9)]
        for uri, label in ((role, "Member"), (ALICE, "Zoe"), *((p, "cache:Get") for p in granted)):
            graph.add((uri, RDF.type, PERSON))
            graph.add((uri, RDFS.label, Literal(label)))
        for permission in granted:
            graph.add((role, URIRef("urn:grants"), permission))
        graph.add((role, URIRef("urn:inheresIn"), ALICE))

        page = network(store, [platform], [], "", 0, 50, SCHEMA)
        assert [item["uri"] for item in page["items"]] == [str(role), str(ALICE)]
        assert [link["target"] for link in page["relations"]] == [str(ALICE)]
        assert page["neighbors"] == [] and not page["relations_truncated"]
        # Nothing else comes after them, and the next pages say so too.
        assert not network(store, [platform], [], "", 0, 5, SCHEMA)["has_more"]
        assert not network(store, [platform], [], "", 5, 5, SCHEMA)["has_more"]
        # Asked for, they lead to the role.
        listed = network(store, [platform], [], "cache", 0, 50, SCHEMA)
        assert len(listed["relations"]) == 9
        assert [item["uri"] for item in listed["neighbors"]] == [str(role)]
        # The role opened by itself: who bears it is drawn, whatever it has no room for.
        alone = network(store, [platform], [], "", 0, 1, SCHEMA, 4, instance_uris=[str(role)])
        assert str(ALICE) in [link["target"] for link in alone["relations"]]
        assert len(alone["relations"]) == 4 and alone["relations_truncated"]

    def test_a_page_with_too_many_links_stays_in_one_piece(self) -> None:
        """Cut in the order of their names, the links of the first would leave no room for
        the ones that join the others (#2236)."""
        store = Dataset()
        graph = store.graph(URIRef(G1))
        people = [URIRef(f"urn:p{i}") for i in range(6)]
        for person in people:
            graph.add((person, RDF.type, PERSON))
            graph.add((person, URIRef("urn:worksIn"), URIRef("urn:team")))
        for i in range(30):
            graph.add((people[0], URIRef("urn:likes"), URIRef(f"urn:thing{i}")))

        page = network(store, [G1], [str(PERSON)], "", 0, 50, SCHEMA, relation_limit=10)
        joined = {link["source"] for link in page["relations"] if link["target"] == "urn:team"}
        assert joined == set(map(str, people))
        assert len(page["relations"]) == 10 and page["relations_truncated"]

    def test_overview_lists_graph_tiles_when_no_graphs_selected(self) -> None:
        data = overview(self.store, self.packs, [], SCHEMA)
        self.assertEqual({g["uri"] for g in data["graph_metrics"]}, {G1, G2, EMPTY})
        self.assertTrue(all(g["triples"] == 0 for g in data["graph_metrics"]))

    def test_catalog_matches_overview_without_dashboard_scans(self) -> None:
        queries: list[str] = []
        dataset = self.store

        class RecordingStore:
            def query(self, query: str) -> Any:
                queries.append(query)
                return dataset.query(query)

        data = catalog(RecordingStore(), self.packs, [G1, G2, EMPTY], SCHEMA)
        self.assertGreaterEqual(len(queries), 3)
        self.assertNotIn("kpis", data)
        self.assertEqual(
            sorted(c["uri"] for c in data["classes"] if c["count"]),
            sorted(c["uri"] for c in self.summary()["classes"]),
        )
        self.assertEqual(len(data["graphs"]), 3)

    def test_catalog_gives_a_class_its_schema_description(self) -> None:
        schema = self.store.graph(URIRef(SCHEMA))
        schema.add(
            (PERSON, URIRef("http://www.w3.org/2004/02/skos/core#definition"), Literal("A human."))
        )
        # A description in a data graph is no schema's: not shown.
        self.g1.add((EMPLOYEE, RDFS.comment, Literal("Said by the data.")))
        found = {c["uri"]: c for c in catalog(self.store, self.packs, [G1, G2], SCHEMA)["classes"]}
        self.assertEqual(found[str(PERSON)]["description"], "A human.")
        self.assertNotIn("description", found[str(EMPLOYEE)])

    def test_term_definitions_prefer_skos_definition_from_the_schema(self) -> None:
        schema = self.store.graph(URIRef(SCHEMA))
        knows, age = URIRef("urn:knows"), URIRef("urn:age")
        schema.add((knows, RDFS.comment, Literal("A comment.")))
        schema.add(
            (knows, URIRef("http://www.w3.org/2004/02/skos/core#definition"), Literal("Knows."))
        )
        schema.add((age, RDFS.comment, Literal("Years lived.")))
        self.g1.add((PERSON, RDFS.comment, Literal("Not the schema's.")))
        found = term_definitions(self.store, [str(knows), str(age), str(PERSON)], SCHEMA)
        self.assertEqual(found, {str(knows): "Knows.", str(age): "Years lived."})

    def test_term_examples_come_from_the_schema_sorted(self) -> None:
        schema = self.store.graph(URIRef(SCHEMA))
        knows = URIRef("urn:knows")
        skos_example = URIRef("http://www.w3.org/2004/02/skos/core#example")
        schema.add((knows, skos_example, Literal("Bob knows Alice.")))
        schema.add(
            (
                knows,
                URIRef("http://purl.obolibrary.org/obo/IAO_0000112"),
                Literal("Alice knows Carol."),
            )
        )
        schema.add((knows, skos_example, Literal("")))
        self.g1.add((PERSON, skos_example, Literal("Not the schema's.")))
        found = term_examples(self.store, [str(knows), str(PERSON)], SCHEMA)
        self.assertEqual(found, {str(knows): ["Alice knows Carol.", "Bob knows Alice."]})

    def test_independent_counts_handle_multiple_types_labels_and_graphs(self) -> None:
        self.g1.add((ALICE, RDFS.label, Literal("Another label")))
        self.g1.add((ALICE, RDF.type, URIRef("urn:ExtraType")))
        kpis = self.summary()["kpis"]
        # Per-graph distinct, summed: Alice is in G1 and G2.
        self.assertEqual(kpis["instances"], 3)
        # Named individuals are a union: Alice in both graphs counts once.
        self.assertEqual(kpis["named_individuals"], 1)
        self.assertEqual(kpis["labeled_instances"], 2)
        self.assertEqual(self.summary([G1])["kpis"]["instances"], 2)
        item = next(i for i in self.page([G1])["items"] if i["uri"] == str(ALICE))
        self.assertEqual(item["label"], "Alice")
        self.assertEqual(item["class_uri"], str(EMPLOYEE))

    def test_network_skips_table_only_counts(self) -> None:
        queries: list[str] = []
        dataset = self.store

        class RecordingStore:
            def query(self, query: str) -> Any:
                queries.append(query)
                return dataset.query(query)

        data = network(RecordingStore(), [G1], [str(EMPLOYEE)], "", 0, 50, SCHEMA)
        self.assertEqual(len(data["items"]), 1)
        self.assertEqual(len(queries), 6)
        self.assertFalse(
            any(
                " AS ?outgoing" in q or " AS ?incoming" in q or " AS ?properties" in q
                for q in queries
            )
        )

    def test_instances_unique_per_graph_and_summed_across_graphs(self) -> None:
        k = self.summary()["kpis"]
        self.assertEqual(k["instances"], 3)
        self.assertEqual(k["named_individuals"], 1)
        # Classes and predicates are unions, not sums.
        self.assertEqual(k["classes"], 2)
        self.assertEqual(k["predicates"], 3)
        single = self.summary([G1])["kpis"]
        self.assertEqual((single["instances"], single["named_individuals"]), (2, 1))

    def test_schema_subject_with_a_custom_metatype_is_not_an_instance(self) -> None:
        self.g1.add((PERSON, RDF.type, URIRef("urn:MetaClass")))
        self.assertEqual(self.summary([G1])["kpis"]["instances"], 2)
        self.assertNotIn(str(PERSON), [i["uri"] for i in self.page()["items"]])

    def test_exact_triples_include_blank_nodes_and_schema(self) -> None:
        self.assertEqual(self.summary()["kpis"]["triples"], len(self.g1) + len(self.g2))

    def test_nonempty_label_coverage(self) -> None:
        self.assertEqual(self.summary([G1])["kpis"]["labeled_instances"], 1)

    def test_empty_graph_is_kept_and_duplicate_labels_are_distinct(self) -> None:
        metrics = self.summary()["graph_metrics"]
        self.assertEqual(len(metrics), 3)
        self.assertEqual(next(g for g in metrics if g["uri"] == EMPTY)["triples"], 0)

    def test_filter_changes_exact_scope(self) -> None:
        self.assertEqual(self.summary([G2])["kpis"]["instances"], 1)
        self.assertEqual({g["uri"] for g in self.summary([G2])["graph_metrics"]}, {G2})

    def test_real_hierarchy_and_class_counts(self) -> None:
        classes = {
            c["uri"]: c for c in catalog(self.store, self.packs, [G1, G2], SCHEMA)["classes"]
        }
        self.assertEqual(classes[str(EMPLOYEE)]["parents"], [str(PERSON)])
        self.assertEqual(classes[str(PERSON)]["count"], 2)
        self.assertEqual(classes[str(PERSON)]["label"], "Person")

    def test_the_hierarchy_goes_through_equivalent_classes_either_way(self) -> None:
        schema = self.store.graph(URIRef(SCHEMA))
        quality, bfo_quality, skill = map(
            URIRef, ["urn:Quality", "http://purl.obolibrary.org/obo/BFO_0000019", "urn:Skill"]
        )
        schema.add((skill, RDFS.subClassOf, quality))
        schema.add((quality, OWL.equivalentClass, bfo_quality))
        # Stated from the other side: the equivalence holds both ways.
        schema.add((bfo_quality, OWL.equivalentClass, PERSON))
        self.g1.add((URIRef("urn:Java"), RDF.type, skill))
        classes = {c["uri"]: c for c in catalog(self.store, self.packs, [G1], SCHEMA)["classes"]}
        self.assertEqual(classes[str(skill)]["parents"], [str(quality)])
        self.assertEqual(classes[str(quality)]["equivalents"], [str(bfo_quality)])
        self.assertEqual(classes[str(PERSON)]["equivalents"], [str(bfo_quality)])

    def test_a_relationship_narrows_the_individuals_to_those_it_links_from(self) -> None:
        page = instances(self.store, [G1], [], "", 0, 50, SCHEMA, predicate="urn:knows")
        self.assertEqual([item["uri"] for item in page["items"]], [str(ALICE)])
        self.assertEqual(
            instances(self.store, [G2], [], "", 0, 50, SCHEMA, predicate="urn:knows")["items"], []
        )

    def test_individuals_picked_by_iri_seed_the_network_with_their_links(self) -> None:
        page = network(
            self.store, [G1], [], "", 0, 50, SCHEMA, instance_uris=[str(ALICE), str(CAROL)]
        )
        self.assertEqual({item["uri"] for item in page["items"]}, {str(ALICE), str(CAROL)})
        self.assertEqual(
            [(r["source"], r["target"]) for r in page["relations"]], [(str(ALICE), str(CAROL))]
        )

    def test_several_graphs_page_their_individuals_in_one_read(self) -> None:
        queries: list[str] = []
        dataset = self.store

        class RecordingStore:
            def query(self, query: str) -> Any:
                queries.append(query)
                return dataset.query(query)

        page = instances(RecordingStore(), [G1, G2, EMPTY], [], "", 0, 50, SCHEMA)
        paging = [q for q in queries if "SELECT DISTINCT ?g ?s" in q]
        self.assertEqual(len(paging), 1)
        self.assertEqual(
            [(i["graph_uri"], i["uri"]) for i in page["items"]],
            sorted(((i["graph_uri"], i["uri"]) for i in page["items"]), key=lambda k: (k[1], k[0])),
        )

    def test_pagination_has_one_row_per_membership_not_per_type(self) -> None:
        first = self.page(limit=1)
        second = self.page(offset=1, limit=1)
        last = self.page(offset=2, limit=1)
        self.assertTrue(first["has_more"])
        self.assertTrue(second["has_more"])
        self.assertFalse(last["has_more"])
        keys = [(p["items"][0]["graph_uri"], p["items"][0]["uri"]) for p in (first, second, last)]
        self.assertEqual(len(set(keys)), 3)

    def test_instance_counts_and_source_graph(self) -> None:
        alice = next(
            i for i in self.page()["items"] if i["uri"] == str(ALICE) and i["graph_uri"] == G1
        )
        self.assertEqual(alice["properties_count"], 1)
        self.assertEqual(alice["domain_relations_count"], 1)
        self.assertEqual(alice["range_relations_count"], 0)

    def test_class_multiselect_is_union(self) -> None:
        self.assertEqual(len(self.page(classes=[str(PERSON), str(EMPLOYEE)])["items"]), 3)
        self.assertEqual(len(self.page(classes=[str(EMPLOYEE)])["items"]), 1)

    def test_unavailable_class_does_not_widen(self) -> None:
        self.assertEqual(self.page(classes=["urn:missing"])["items"], [])

    def test_search_labels_iris_and_injection(self) -> None:
        self.assertEqual(len(self.page(search="alice")["items"]), 2)
        self.assertEqual(len(self.page(search="urn:Carol")["items"]), 1)
        self.assertEqual(self.page(search='" } UNION { ?s ?p ?o } #')["items"], [])

    def test_graph_access_is_resolved_before_queries(self) -> None:
        self.assertEqual(resolve_graphs(self.packs, []), sorted([G1, G2, EMPTY]))
        self.assertEqual(resolve_graphs(self.packs, [G1, G1]), [G1])
        with self.assertRaises(GraphAccessError):
            resolve_graphs(self.packs, [G1, "urn:private"])
        with self.assertRaises(GraphAccessError):
            resolve_graphs([], [G1])
        with self.assertRaises(GraphQuerySpecError):
            resolve_graphs(self.packs, ["urn:g> } UNION {"])

    def test_empty_catalog_does_not_query_default_or_all_graphs(self) -> None:
        class FailStore:
            def query(self, query: str) -> Never:
                raise AssertionError("must not query")

        self.assertEqual(overview(FailStore(), [], [], SCHEMA)["kpis"]["instances"], 0)
        self.assertEqual(instances(FailStore(), [], [], "", 0, 50, SCHEMA)["items"], [])

    def test_network_keeps_scope_and_immediate_neighbors(self) -> None:
        car = URIRef("urn:Car1")
        self.g1.add((ALICE, URIRef("urn:drives"), car))
        self.g1.add((car, RDFS.label, Literal("Car one")))
        self.g2.add((ALICE, URIRef("urn:secret"), URIRef("urn:Hidden")))
        data = network(self.store, [G1], [str(EMPLOYEE)], "", 0, 50, SCHEMA)
        self.assertEqual([item["uri"] for item in data["items"]], [str(ALICE)])
        self.assertEqual({item["uri"] for item in data["neighbors"]}, {str(CAROL), str(car)})
        self.assertEqual({row["graph_uri"] for row in data["relations"]}, {G1})
        self.assertNotIn("urn:secret", [row["predicate"] for row in data["relations"]])
        self.assertEqual(
            next(item["label"] for item in data["neighbors"] if item["uri"] == str(car)),
            "Car one",
        )

    def test_network_links_instances_not_the_classes_they_name(self) -> None:
        action = URIRef("urn:action/Get")
        self.g1.add((ALICE, URIRef("urn:mayDo"), action))
        self.g1.add((action, RDF.type, OWL.Class))
        data = network(self.store, [G1], [str(EMPLOYEE)], "", 0, 50, SCHEMA)
        self.assertEqual({item["uri"] for item in data["neighbors"]}, {str(CAROL)})
        self.assertNotIn("urn:mayDo", [row["predicate"] for row in data["relations"]])
        # The individual's own page still says it.
        page = neighbors(self.store, [G1], str(ALICE), SCHEMA)
        self.assertIn(str(action), {item["uri"] for item in page["items"]})

    def test_a_neighbour_s_class_is_named_as_a_page_of_instances_names_it(self) -> None:
        instant, kind = URIRef("urn:instant/1"), URIRef("urn:onto/TemporalInstant")
        self.g1.add((ALICE, URIRef("urn:since"), instant))
        self.g1.add((instant, RDF.type, kind))
        self.store.graph(URIRef(SCHEMA)).add((kind, RDFS.label, Literal("temporal instant")))
        linked = network(self.store, [G1], [str(EMPLOYEE)], "", 0, 50, SCHEMA)["neighbors"]
        listed = neighbors(self.store, [G1], str(ALICE), SCHEMA)["items"]
        for found in (linked, listed):
            labels = {item["uri"]: item["class_label"] for item in found}
            self.assertEqual(labels[str(instant)], "temporal instant")

    def test_network_carries_logos_and_portraits(self) -> None:
        car = URIRef("urn:Car1")
        self.g1.add((ALICE, URIRef("urn:abi/portrait_url"), Literal("/api/portraits/alice.png")))
        self.g1.add((ALICE, URIRef("urn:abi/portrait_path"), Literal("drive/alice.png")))
        self.g1.add((ALICE, URIRef("urn:drives"), car))
        self.g1.add((car, URIRef("urn:abi/logo_url"), Literal("https://example.org/car.svg")))
        # A local file is no URL the browser can read.
        self.g1.add((CAROL, URIRef("urn:abi/logo_url"), Literal("file:///tmp/carol.png")))
        data = network(self.store, [G1], [str(EMPLOYEE)], "", 0, 50, SCHEMA)
        self.assertEqual(data["items"][0]["image"], "/api/portraits/alice.png")
        images = {item["uri"]: item.get("image") for item in data["neighbors"]}
        self.assertEqual(images, {str(car): "https://example.org/car.svg", str(CAROL): None})

    def test_neighbors_distribution_first_then_a_page(self) -> None:
        car = URIRef("urn:Car1")
        self.g1.add((ALICE, URIRef("urn:drives"), car))
        self.g1.add((car, RDFS.label, Literal("Car one")))
        self.g1.add((car, RDF.type, URIRef("urn:Car")))
        self.g1.add((ALICE, URIRef("urn:age"), Literal(40)))
        self.g2.add((ALICE, URIRef("urn:secret"), URIRef("urn:Hidden")))
        data = neighbors(self.store, [G1], str(ALICE), SCHEMA)
        # Literals and rdf:type are not relations; G2 is not read.
        self.assertEqual(
            {(d["direction"], d["predicate"], d["count"]) for d in data["distribution"]},
            {("out", "urn:drives", 1), ("out", "urn:knows", 1)},
        )
        self.assertEqual(data["total"], 2)
        self.assertEqual({item["uri"] for item in data["items"]}, {str(CAROL), str(car)})
        described = next(item for item in data["items"] if item["uri"] == str(car))
        self.assertEqual(
            (described["label"], described["class_uri"], described["graph_uri"]),
            ("Car one", "urn:Car", G1),
        )
        self.assertTrue(all(r["source"] == str(ALICE) for r in data["relations"]))

    def test_neighbors_pages_by_predicate_and_direction(self) -> None:
        for n in range(5):
            self.g1.add((URIRef(f"urn:Fan{n}"), URIRef("urn:follows"), ALICE))
        first = neighbors(self.store, [G1], str(ALICE), SCHEMA, direction="in", limit=2)
        self.assertEqual(first["total"], 5)
        self.assertTrue(first["has_more"])
        self.assertEqual([r["target"] for r in first["relations"]], [str(ALICE)] * 2)
        rest = neighbors(self.store, [G1], str(ALICE), SCHEMA, direction="in", offset=4, limit=2)
        self.assertFalse(rest["has_more"])
        self.assertEqual(len(rest["items"]), 1)
        only = neighbors(self.store, [G1], str(ALICE), SCHEMA, predicate="urn:knows")
        self.assertEqual([item["uri"] for item in only["items"]], [str(CAROL)])
        self.assertEqual(only["total"], 1)
        self.assertEqual(neighbors(self.store, [], str(ALICE), SCHEMA)["items"], [])
        with self.assertRaises(GraphQuerySpecError):
            neighbors(self.store, [G1], str(ALICE), SCHEMA, direction="sideways")

    def test_snapshot_keeps_relation_types_and_class_links(self) -> None:
        snap = graph_snapshot(self.store, G1)
        self.assertEqual(snap["relation_counts"], {"urn:knows": 1})
        # Alice is a Person and an Employee: the one triple links both of her classes to Carol's.
        self.assertEqual(
            {(link["source"], link["target"], link["count"]) for link in snap["class_links"]},
            {(str(PERSON), str(PERSON), 1), (str(EMPLOYEE), str(PERSON), 1)},
        )
        self.assertEqual(graph_class_links(self.store, G1, limit=1)[0]["count"], 1)
        data = self.summary([G1, G2])
        self.assertEqual(
            data["relation_types"], [{"uri": "urn:knows", "label": "urn:knows", "count": 1}]
        )
        self.assertEqual(len(data["class_links"]), 2)

    def test_composition_is_unknown_for_an_older_snapshot(self) -> None:
        def older(_: Any, uri: str) -> dict[str, Any]:
            snap = graph_snapshot(self.store, uri)
            return {k: v for k, v in snap.items() if k not in ("relation_counts", "class_links")}

        data = overview(self.store, self.packs, [G1], SCHEMA, snapshot=older)
        self.assertIsNone(data["relation_types"])
        self.assertIsNone(data["class_links"])

    def test_network_paging_incoming_edges_and_duplicate_memberships(self) -> None:
        data = network(self.store, [G1], [str(PERSON)], "", 1, 1, SCHEMA)
        self.assertEqual([item["uri"] for item in data["items"]], [str(CAROL)])
        self.assertEqual(data["relations"][0]["source"], str(ALICE))
        self.g2.add((ALICE, URIRef("urn:knows"), CAROL))
        data = network(self.store, [G1, G2], [], "Alice", 0, 50, SCHEMA)
        self.assertEqual(len(data["items"]), 2)
        self.assertEqual(len(data["relations"]), 2)
        self.assertEqual({item["graph_uri"] for item in data["neighbors"]}, {G1, G2})

    def test_network_bound_and_no_results(self) -> None:
        self.g1.add((ALICE, URIRef("urn:knows"), URIRef("urn:Third")))
        data = network(self.store, [G1], [], "", 0, 50, SCHEMA, relation_limit=1)
        self.assertEqual(len(data["relations"]), 1)
        self.assertTrue(data["relations_truncated"])
        empty = network(self.store, [G1], [], "No match", 0, 50, SCHEMA)
        self.assertEqual(empty["relations"], [])
        self.assertEqual(empty["neighbors"], [])
        self.assertFalse(empty["relations_truncated"])

    @unittest.skipUnless(
        os.environ.get("FUSEKI_TEST_QUERY_URL"),
        "Set FUSEKI_TEST_QUERY_URL to an isolated Fuseki query endpoint",
    )
    def test_generated_queries_execute_on_fuseki(self) -> None:
        """Exercise every projection query on Jena as well as RDFLib.

        The fixture supplies rows to generate dependent queries. Fuseki only
        receives SELECT queries, so this test does not change its dataset.
        """
        queries: list[str] = []
        dataset = self.store

        class RecordingStore:
            def query(self, query: str) -> Any:
                queries.append(query)
                return dataset.query(query)

        store = RecordingStore()
        catalog(store, self.packs, [G1, G2], SCHEMA)
        overview(store, self.packs, [G1, G2], SCHEMA)
        instances(store, [G1, G2], [str(PERSON)], "Alice", 0, 50, SCHEMA)
        network(store, [G1], [str(EMPLOYEE)], "", 0, 50, SCHEMA)
        for query in dict.fromkeys(queries):
            with self.subTest(query=query):
                response = requests.post(
                    os.environ["FUSEKI_TEST_QUERY_URL"],
                    data=query.encode(),
                    headers={
                        "Content-Type": "application/sparql-query",
                        "Accept": "application/sparql-results+json",
                    },
                    timeout=10,
                )
                self.assertEqual(response.status_code, 200, response.text)

    def test_metric_read_failure_degrades_to_unavailable(self) -> None:
        dataset = self.store

        class DamagedStore:
            # Mimics a TDB2 node-table read error on literal objects only.
            def query(self, query: str) -> Any:
                if "isLiteral(?o)" in query or "STRLEN" in query:
                    raise RuntimeError("NodeTableTRDF/Read")
                return dataset.query(query)

        data = overview(DamagedStore(), self.packs, [G1, G2], SCHEMA)
        k = data["kpis"]
        self.assertIsNone(k["relations"])
        self.assertIsNone(k["literal_values"])
        self.assertIsNone(k["labeled_instances"])
        self.assertEqual(k["instances"], 3)
        self.assertEqual(k["triples"], len(self.g1) + len(self.g2))
        self.assertEqual(data["unavailable"], ["labeled_instances", "literal_values", "relations"])
        self.assertIsNone(data["graph_metrics"][0]["relations"])

    def test_consolidation_uses_supplied_snapshots_concurrently(self) -> None:
        calls: list[str] = []

        def snapshot(store: Any, uri: str) -> dict[str, Any]:
            calls.append(uri)
            return graph_snapshot(store, uri)

        data = overview(
            self.store,
            self.packs,
            [G1, G2, EMPTY],
            SCHEMA,
            snapshot=snapshot,
            max_workers=3,
        )
        self.assertEqual(sorted(calls), [EMPTY, G1, G2])
        self.assertEqual([g["uri"] for g in data["graph_metrics"]], [G1, G2, EMPTY])
        self.assertEqual(data["kpis"], self.summary()["kpis"])

    def test_pending_graph_is_excluded_from_partial_totals(self) -> None:
        def snapshot(store: Any, uri: str) -> dict[str, Any] | None:
            return None if uri == G2 else graph_snapshot(store, uri)

        data = overview(self.store, self.packs, [G1, G2, EMPTY], SCHEMA, snapshot=snapshot)
        self.assertEqual(data["pending"], [G2])
        # Totals cover the ready graphs; the pending one is listed as excluded.
        self.assertEqual(data["kpis"]["instances"], 2)
        self.assertEqual(data["excluded"]["instances"], [G2])
        self.assertEqual(data["excluded"]["triples"], [G2])
        self.assertEqual([g["uri"] for g in data["graph_metrics"]], [G1, G2, EMPTY])
        self.assertTrue(data["graph_metrics"][1]["pending"])
        self.assertEqual(data["graph_metrics"][0]["instances"], 2)

    def test_skipped_metrics_are_not_queried(self) -> None:
        queries: list[str] = []
        dataset = self.store

        class RecordingStore:
            def query(self, query: str) -> Any:
                queries.append(query)
                return dataset.query(query)

        snap = graph_snapshot(RecordingStore(), G1, skip=["relations"])
        self.assertEqual(snap["unavailable"], ["relations", "literal_values"])
        self.assertFalse(any("isLiteral(?o)" in q for q in queries))
        self.assertEqual(snap["instances"], 2)

    def test_consolidation_excludes_graphs_missing_a_metric(self) -> None:
        dataset = self.store

        class G2Damaged:
            def query(self, query: str) -> Any:
                if "<urn:g2>" in query and "isLiteral(?o)" in query:
                    raise RuntimeError("NodeTableTRDF/Read")
                return dataset.query(query)

        data = overview(G2Damaged(), self.packs, [G1, G2], SCHEMA)
        g1 = graph_snapshot(self.store, G1)
        self.assertEqual(data["kpis"]["relations"], g1["relations"])
        self.assertEqual(data["kpis"]["literal_values"], g1["literal_values"])
        self.assertEqual(data["excluded"], {"relations": [G2], "literal_values": [G2]})
        self.assertEqual(data["kpis"]["instances"], 3)

    def test_unbound_sum_is_a_failure_not_zero(self) -> None:
        class Row(dict[str, Any]):
            def asdict(self) -> dict[str, Any]:
                return dict(self)

        dataset = self.store

        class UnboundSums:
            # Jena returns an unbound aggregate when a value cannot be read.
            def query(self, query: str) -> Any:
                if "isLiteral(?o)" in query:
                    return [Row()]
                return dataset.query(query)

        snap = graph_snapshot(UnboundSums(), G1)
        self.assertIsNone(snap["relations"])
        self.assertEqual(snap["unavailable"], ["relations", "literal_values"])
        self.assertEqual(snap["transient"], [])

    def test_outage_is_marked_transient(self) -> None:
        dataset = self.store

        class Flaky:
            def query(self, query: str) -> Any:
                if "?s a ?instanceType" in query:
                    raise ConnectionResetError(104, "Connection reset by peer")
                return dataset.query(query)

        snap = graph_snapshot(Flaky(), G1)
        self.assertEqual(snap["transient"], ["instances", "named_individuals"])

    def test_timeout_is_remembered_not_transient(self) -> None:
        dataset = self.store

        class ReadTimeout(OSError):
            pass

        class Slow:
            def query(self, query: str) -> Any:
                if "?s a ?instanceType" in query:
                    raise ReadTimeout("Read timed out")
                return dataset.query(query)

        snap = graph_snapshot(Slow(), G1)
        self.assertIn("instances", snap["unavailable"])
        self.assertEqual(snap["transient"], [])

    def test_catalog_uses_supplied_class_counts_without_scanning(self) -> None:
        queries: list[str] = []
        dataset = self.store

        class RecordingStore:
            def query(self, query: str) -> Any:
                queries.append(query)
                return dataset.query(query)

        data = catalog(
            RecordingStore(),
            self.packs,
            [G1, G2],
            SCHEMA,
            class_counts={str(PERSON): 3, str(EMPLOYEE): 1},
        )
        self.assertFalse(any("COUNT(DISTINCT ?s)" in q for q in queries))
        classes = {c["uri"]: c for c in data["classes"]}
        self.assertEqual(classes[str(PERSON)]["count"], 3)
        self.assertEqual(classes[str(PERSON)]["label"], "Person")
        self.assertEqual(classes[str(EMPLOYEE)]["parents"], [str(PERSON)])

    def test_unreadable_predicate_only_drops_that_predicate(self) -> None:
        dataset = self.store

        class OnePredicateDamaged:
            def query(self, query: str) -> Any:
                if "<urn:knows>" in query and "isLiteral(?o)" in query:
                    raise RuntimeError("NodeTableTRDF/Read")
                return dataset.query(query)

        snap = graph_snapshot(OnePredicateDamaged(), G1)
        full = graph_snapshot(self.store, G1)
        self.assertEqual(snap["unreadable_predicates"], ["urn:knows"])
        self.assertEqual(snap["relations"], full["relations"] - 1)
        self.assertEqual(snap["literal_values"], full["literal_values"])
        self.assertEqual(snap["unavailable"], [])

    def test_query_failure_is_not_zero(self) -> None:
        class FailStore:
            def query(self, query: str) -> Never:
                raise RuntimeError("offline")

        with self.assertRaises(RuntimeError):
            overview(FailStore(), self.packs, [G1], SCHEMA)


class GraphListingTest(unittest.TestCase):
    """The per-graph properties the Knowledge graph database shows."""

    def setUp(self) -> None:
        self.store = Dataset()
        self.store.graph(URIRef(G1)).add((ALICE, RDF.type, PERSON))
        self.packs = [
            GraphPackData(
                role_label="data",
                graphs=[
                    GraphInfoData(
                        id=G1,
                        uri=G1,
                        label="Sales",
                        role_label="data",
                        can_write=True,
                        updated_at="2026-11-30T10:00:00+00:00",
                        description="Orders and invoices",
                    ),
                    GraphInfoData(id=G2, uri=G2, label="Leads", role_label="data"),
                ],
            )
        ]

    def test_overview_tiles_carry_access_update_date_and_description(self) -> None:
        for graphs in ([G1, G2], []):
            data = overview(self.store, self.packs, graphs, SCHEMA)
            tiles = {g["uri"]: g for g in data["graph_metrics"]}
            self.assertIs(tiles[G1]["can_write"], True)
            self.assertEqual(tiles[G1]["updated_at"], "2026-11-30T10:00:00+00:00")
            self.assertEqual(tiles[G1]["description"], "Orders and invoices")
            self.assertIs(tiles[G2]["can_write"], False)
            self.assertIsNone(tiles[G2]["updated_at"])
            self.assertIsNone(tiles[G2]["description"])

    def test_owners_name_the_workspace_of_each_graph(self) -> None:
        data = overview(self.store, self.packs, [G1, G2], SCHEMA)
        listed = with_owners(data, {G1: "ws-1", G2: "ws-2", "urn:other": "ws-3"}, {"ws-1": "Acme"})
        tiles = {g["uri"]: g for g in listed["graph_metrics"]}
        self.assertEqual(tiles[G1]["owner_workspace_id"], "ws-1")
        self.assertEqual(tiles[G1]["owner_workspace_name"], "Acme")
        # A workspace whose name is unknown keeps its id only.
        self.assertEqual(tiles[G2]["owner_workspace_id"], "ws-2")
        self.assertIsNone(tiles[G2]["owner_workspace_name"])
        catalog_entries = {g["uri"]: g for g in listed["graphs"]}
        self.assertEqual(catalog_entries[G1]["owner_workspace_name"], "Acme")

    def test_a_graph_placed_nowhere_has_no_owner(self) -> None:
        data = overview(self.store, self.packs, [G1], SCHEMA)
        tile = with_owners(data, {}, {})["graph_metrics"][0]
        self.assertIsNone(tile["owner_workspace_id"])
        self.assertIsNone(tile["owner_workspace_name"])

    def test_update_dates_come_from_the_catalog_the_latest_first(self) -> None:
        nexus = "urn:nexus"
        kg = URIRef("http://ontology.naas.ai/nexus/KnowledgeGraph")
        created = URIRef("http://purl.org/dc/terms/created")
        modified = URIRef("http://purl.org/dc/terms/modified")
        catalog_graph = self.store.graph(URIRef(nexus))
        for uri in (G1, G2, EMPTY):
            catalog_graph.add((URIRef(uri), RDF.type, kg))
        catalog_graph.add((URIRef(G1), created, Literal("2026-01-01T00:00:00+00:00")))
        catalog_graph.add((URIRef(G1), modified, Literal("2026-11-30T10:00:00+00:00")))
        catalog_graph.add((URIRef(G2), created, Literal("2026-02-01T00:00:00+00:00")))
        self.assertEqual(
            catalog_update_dates(self.store, nexus, str(kg)),
            {G1: "2026-11-30T10:00:00+00:00", G2: "2026-02-01T00:00:00+00:00"},
        )

    def test_update_dates_are_a_nicety_a_failed_read_is_none(self) -> None:
        class FailStore:
            def query(self, query: str) -> Never:
                raise RuntimeError("offline")

        self.assertEqual(catalog_update_dates(FailStore(), "urn:nexus", "urn:KG"), {})


class ExplorerEndpointTest(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls) -> None:
        # Supply only the configuration read at service import. No engine is started.
        from naas_abi import ABIModule

        config = SimpleNamespace(
            configuration=SimpleNamespace(
                nexus_config=SimpleNamespace(ontology_base_uri="http://ontology.naas.ai/nexus/")
            )
        )
        with patch.object(ABIModule, "get_instance", return_value=config):
            from naas_abi.apps.nexus.apps.api.app.services.graph.adapters.primary import (
                graph__primary_adapter__FastAPI,
            )

            assert graph__primary_adapter__FastAPI.router

    async def test_catalog_workspace_guard_and_forbidden_graph(self) -> None:
        from fastapi import HTTPException
        from naas_abi.apps.nexus.apps.api.app.services.graph.adapters.primary import (
            graph__primary_adapter__FastAPI as api,
        )

        service: Any = SimpleNamespace(
            explorer_catalog=AsyncMock(side_effect=GraphAccessError("denied"))
        )
        with patch.object(api, "graph_section_service", AsyncMock(side_effect=HTTPException(403))):
            with self.assertRaises(HTTPException):
                await api.explorer_catalog(
                    api.ExplorerRequest(workspace_id="ws"),
                    cast(Any, SimpleNamespace(id="user")),
                    service,
                )
        service.explorer_catalog.assert_not_called()
        with patch.object(api, "graph_section_service", AsyncMock(return_value=service)):
            with self.assertRaises(HTTPException) as caught:
                await api.explorer_catalog(
                    api.ExplorerRequest(workspace_id="ws", graph_uris=["urn:hidden"]),
                    cast(Any, SimpleNamespace(id="user")),
                    service,
                )
            self.assertEqual(caught.exception.status_code, 403)

    async def test_workspace_membership_guard_precedes_overview(self) -> None:
        from fastapi import HTTPException
        from naas_abi.apps.nexus.apps.api.app.services.graph.adapters.primary import (
            graph__primary_adapter__FastAPI as api,
        )

        service: Any = SimpleNamespace(explorer_overview=AsyncMock())
        with patch.object(api, "graph_section_service", AsyncMock(side_effect=HTTPException(403))):
            with self.assertRaises(HTTPException):
                await api.explorer_overview(
                    api.ExplorerRequest(workspace_id="ws"),
                    cast(Any, SimpleNamespace(id="user")),
                    service,
                )
        service.explorer_overview.assert_not_called()

    async def test_workspace_membership_guard_precedes_instances(self) -> None:
        from fastapi import HTTPException
        from naas_abi.apps.nexus.apps.api.app.services.graph.adapters.primary import (
            graph__primary_adapter__FastAPI as api,
        )

        service: Any = SimpleNamespace(explorer_instances=AsyncMock())
        with patch.object(api, "graph_section_service", AsyncMock(side_effect=HTTPException(403))):
            with self.assertRaises(HTTPException):
                await api.explorer_instances(
                    api.ExplorerInstancesRequest(workspace_id="ws"),
                    cast(Any, SimpleNamespace(id="user")),
                    service,
                )
        service.explorer_instances.assert_not_called()

    async def test_network_workspace_guard_and_forbidden_graph(self) -> None:
        from fastapi import HTTPException
        from naas_abi.apps.nexus.apps.api.app.services.graph.adapters.primary import (
            graph__primary_adapter__FastAPI as api,
        )

        service: Any = SimpleNamespace(
            explorer_network=AsyncMock(side_effect=GraphAccessError("denied"))
        )
        with patch.object(api, "graph_section_service", AsyncMock(side_effect=HTTPException(403))):
            with self.assertRaises(HTTPException):
                await api.explorer_network(
                    api.ExplorerInstancesRequest(workspace_id="ws"),
                    cast(Any, SimpleNamespace(id="user")),
                    service,
                )
        service.explorer_network.assert_not_called()
        with patch.object(api, "graph_section_service", AsyncMock(return_value=service)):
            with self.assertRaises(HTTPException) as caught:
                await api.explorer_network(
                    api.ExplorerInstancesRequest(workspace_id="ws", graph_uris=["urn:hidden"]),
                    cast(Any, SimpleNamespace(id="user")),
                    service,
                )
            self.assertEqual(caught.exception.status_code, 403)

    async def test_neighbors_workspace_guard_and_forbidden_graph(self) -> None:
        from fastapi import HTTPException
        from naas_abi.apps.nexus.apps.api.app.services.graph.adapters.primary import (
            graph__primary_adapter__FastAPI as api,
        )

        service: Any = SimpleNamespace(
            explorer_neighbors=AsyncMock(side_effect=GraphAccessError("denied"))
        )
        request = api.ExplorerNeighborsRequest(workspace_id="ws", instance_uri="urn:a")
        with patch.object(api, "graph_section_service", AsyncMock(side_effect=HTTPException(403))):
            with self.assertRaises(HTTPException):
                await api.explorer_neighbors(
                    request, cast(Any, SimpleNamespace(id="user")), service
                )
        service.explorer_neighbors.assert_not_called()
        with patch.object(api, "graph_section_service", AsyncMock(return_value=service)):
            with self.assertRaises(HTTPException) as caught:
                await api.explorer_neighbors(
                    request, cast(Any, SimpleNamespace(id="user")), service
                )
            self.assertEqual(caught.exception.status_code, 403)
        with self.assertRaises(ValueError):
            api.ExplorerNeighborsRequest(workspace_id="ws", instance_uri="urn:a", limit=101)

    async def test_pagination_validation_and_graph_error(self) -> None:
        from fastapi import HTTPException
        from naas_abi.apps.nexus.apps.api.app.services.graph.adapters.primary import (
            graph__primary_adapter__FastAPI as api,
        )
        from pydantic import ValidationError

        for kwargs in ({"limit": 0}, {"limit": 101}, {"offset": -1}):
            with self.assertRaises(ValidationError):
                api.ExplorerInstancesRequest(workspace_id="ws", **kwargs)
        service: Any = SimpleNamespace(
            explorer_overview=AsyncMock(side_effect=GraphAccessError("unavailable"))
        )
        with patch.object(api, "graph_section_service", AsyncMock(return_value=service)):
            with self.assertRaises(HTTPException) as caught:
                await api.explorer_overview(
                    api.ExplorerRequest(workspace_id="ws"),
                    cast(Any, SimpleNamespace(id="user")),
                    service,
                )
        self.assertEqual(caught.exception.status_code, 403)
