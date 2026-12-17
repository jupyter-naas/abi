"""Exercise discovery before dictionary projection: ontologies are listed, process slices are not."""

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from naas_abi.apps.nexus.apps.api.app.services.ontology import service as ontology_service_module
from naas_abi.apps.nexus.apps.api.app.services.ontology.service import OntologyService


class MemoryCache:
    """Stand-in for the filesystem bucket cache, so tests never touch storage/."""

    def __init__(self) -> None:
        self.data: dict[str, dict] = {}

    def get(self, key: str) -> dict:
        return self.data[key]

    def set_json(self, key: str, value: dict) -> None:
        self.data[key] = value

    def exists(self, key: str) -> bool:
        return key in self.data

    def delete(self, key: str) -> None:
        del self.data[key]


def service_for(paths: list[Path]) -> OntologyService:
    module = SimpleNamespace(ontologies=[str(path) for path in paths])
    module.engine = SimpleNamespace(modules={"example": module})
    return OntologyService(abi_module_getter=lambda: module)


class CatalogTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.cache = MemoryCache()
        patcher = patch.object(ontology_service_module, "_bfo_bucket_cache", self.cache)
        patcher.start()
        self.addCleanup(patcher.stop)

    async def test_ontologies_are_discovered_and_process_slices_are_not(self):
        with TemporaryDirectory() as directory:
            root = Path(directory) / "example" / "ontologies"
            paths = []
            for folder, name in (
                ("modules", "Reference"),
                ("processes", "Ledger"),
                ("sandbox", "Draft"),
                ("imports", "Dependency"),
                ("queries", "Queries"),
            ):
                path = root / folder / (name + ".ttl")
                path.parent.mkdir(parents=True, exist_ok=True)
                header = (
                    ""
                    if name == "Queries"
                    else '<urn:ontology> a owl:Ontology; rdfs:label "Test ontology" .'
                )
                path.write_text(f"""@prefix owl: <http://www.w3.org/2002/07/owl#> .
                    @prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
                    @prefix abi: <http://ontology.naas.ai/abi/> .
                    {header}
                    <urn:system> a owl:Class; abi:systemViewKind "system" .
                """)
                paths.append(path)
            service = service_for(paths)
            files = await service.list_ontology_files()
            # Any ontologies/**/*.ttl declaring owl:Ontology, except process
            # slices (consolidated into modules/) and sandbox drafts.
            self.assertEqual(
                {Path(item.path).name for item in files}, {"Reference.ttl", "Dependency.ttl"}
            )
            self.assertEqual(len(files), 2)  # registered more than once above
            data = await service.workspace_dictionary(["example:Reference.ttl"])
            self.assertEqual(data["file_count"], 1)
            self.assertEqual(data["loaded_file_count"], 1)
            self.assertEqual(data["items"][0]["systemViewKind"], "system")
            self.assertEqual([item["id"] for item in data["ontologies"]], ["urn:ontology"])
            self.assertEqual(
                data["ontologies"][0]["metadata"]["label"],
                [str(root / "modules" / "Reference.ttl")],
            )
            self.assertEqual((await service.workspace_dictionary([]))["ontologies"], [])
            self.assertEqual(await service.list_ontology_files(catalog_refs=[]), [])

    async def test_a_moved_or_broken_file_is_skipped_not_fatal(self):
        # The module lists its files at boot: a file moved or deleted since,
        # or one that no longer parses, must not hide every other ontology.
        with TemporaryDirectory() as directory:
            root = Path(directory) / "example" / "ontologies" / "modules"
            root.mkdir(parents=True)
            good = root / "Good.ttl"
            good.write_text(
                "@prefix owl: <http://www.w3.org/2002/07/owl#> .\n<urn:good> a owl:Ontology .\n"
            )
            broken = root / "Broken.ttl"
            broken.write_text("this is not turtle")
            files = await service_for([root / "Moved.ttl", broken, good]).list_ontology_files()
            self.assertEqual([Path(item.path).name for item in files], ["Good.ttl"])

    async def test_dictionary_entities_carry_bfo_bucket_through_imports(self):
        # Neither class names a BFO root in the workspace file: the bucket is
        # only reachable through the bundled CCO import (Planned Act -> process)
        # or an equivalence to a CCO class.
        with TemporaryDirectory() as directory:
            path = Path(directory) / "example" / "ontologies" / "modules" / "Work.ttl"
            path.parent.mkdir(parents=True)
            path.write_text("""@prefix owl: <http://www.w3.org/2002/07/owl#> .
                @prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
                @prefix cco: <https://www.commoncoreontologies.org/> .
                <urn:work> a owl:Ontology ;
                    owl:imports <https://www.commoncoreontologies.org/EventOntology> ,
                                <https://www.commoncoreontologies.org/AgentOntology> .
                <urn:ActOfWorking> a owl:Class ; rdfs:subClassOf cco:ont00000228 .
                <urn:Human> a owl:Class ; owl:equivalentClass cco:ont00001262 .
                <urn:Orphan> a owl:Class ; rdfs:subClassOf <urn:Nowhere> .
            """)
            data = await service_for([path]).workspace_dictionary(["example:Work.ttl"])
            buckets = {
                item["id"]: item.get("bfoBucket")
                for item in data["items"]
                if item["type"] == "entity"
            }
            self.assertEqual(
                buckets["urn:ActOfWorking"], "http://purl.obolibrary.org/obo/BFO_0000015"
            )
            self.assertEqual(buckets["urn:Human"], "http://purl.obolibrary.org/obo/BFO_0000040")
            self.assertIsNone(buckets["urn:Orphan"])
            # Ancestors run through the same imports, nearest first: the
            # bucket view nests classes under them.
            ancestors = {
                item["id"]: item["bfoAncestors"]
                for item in data["items"]
                if item["type"] == "entity"
            }
            self.assertEqual(
                ancestors["urn:ActOfWorking"][0], "https://www.commoncoreontologies.org/ont00000228"
            )
            self.assertIn(
                "http://purl.obolibrary.org/obo/BFO_0000015", ancestors["urn:ActOfWorking"]
            )
            self.assertEqual(
                ancestors["urn:Human"][0], "https://www.commoncoreontologies.org/ont00001262"
            )
            self.assertIn("http://purl.obolibrary.org/obo/BFO_0000040", ancestors["urn:Human"])
            self.assertEqual(ancestors["urn:Orphan"], [])  # unresolved: direct parents only

    async def test_referenced_classes_get_label_and_bucket_from_imports(self):
        # cco:ont00000468 (Office Building) is only declared in the bundled CCO
        # FacilityOntology: its label and bucket come from the import.
        with TemporaryDirectory() as directory:
            path = Path(directory) / "example" / "ontologies" / "modules" / "Work.ttl"
            path.parent.mkdir(parents=True)
            path.write_text("""@prefix owl: <http://www.w3.org/2002/07/owl#> .
                @prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
                @prefix cco: <https://www.commoncoreontologies.org/> .
                <urn:work> a owl:Ontology ;
                    owl:imports <https://www.commoncoreontologies.org/FacilityOntology> .
                <urn:Desk> a owl:Class ; rdfs:label "Desk" ; rdfs:subClassOf cco:ont00000468 .
            """)
            service = service_for([path])
            data = await service.workspace_dictionary(["example:Work.ttl"])
            desk = next(item for item in data["items"] if item["id"] == "urn:Desk")
            office = desk["parents"][0]
            self.assertEqual(office["id"], "https://www.commoncoreontologies.org/ont00000468")
            self.assertEqual(office["name"], "Office Building")
            self.assertEqual(office["bfoBucket"], "http://purl.obolibrary.org/obo/BFO_0000040")
            self.assertIn("http://purl.obolibrary.org/obo/BFO_0000040", office["bfoAncestors"])
            self.assertEqual(desk["bfoBucket"], "http://purl.obolibrary.org/obo/BFO_0000040")

            # Known buckets are served from the cache, without walking the graph again.
            with patch.object(
                ontology_service_module, "_bfo_bucket", side_effect=AssertionError("walked")
            ):
                cached = await service.workspace_dictionary(["example:Work.ttl"])
            self.assertEqual(
                next(item for item in cached["items"] if item["id"] == "urn:Desk")["bfoBucket"],
                "http://purl.obolibrary.org/obo/BFO_0000040",
            )

            # Refresh forgets the cached value and resolves it again.
            key = ontology_service_module._bfo_bucket_cache_key("urn:Desk", [str(path)])
            self.cache.set_json(key, {"bucket": "http://purl.obolibrary.org/obo/BFO_0000015"})
            refreshed = await service.refresh_bfo_bucket("urn:Desk", ["example:Work.ttl"])
            self.assertEqual(refreshed, "http://purl.obolibrary.org/obo/BFO_0000040")
            self.assertEqual(self.cache.data[key]["bucket"], refreshed)

    async def test_a_bucket_is_remembered_for_the_catalog_that_resolved_it(self):
        """Buckets were cached by class IRI alone, across workspaces: what one catalog
        says of ``urn:Desk`` became what every other's showed (#904, Bn9)."""
        with TemporaryDirectory() as directory:
            prefixes = """@prefix owl: <http://www.w3.org/2002/07/owl#> .
                @prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
                @prefix obo: <http://purl.obolibrary.org/obo/> .
            """
            paths = {}
            for name, parent in (("Things", "BFO_0000040"), ("Events", "BFO_0000015")):
                path = Path(directory) / "example" / "ontologies" / "modules" / f"{name}.ttl"
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(
                    prefixes
                    + f"<urn:{name}> a owl:Ontology .\n"
                    + f"<urn:Desk> a owl:Class ; rdfs:subClassOf obo:{parent} .\n"
                )
                paths[name] = path
            service = service_for(list(paths.values()))

            async def desk(ref: str) -> str:
                data = await service.workspace_dictionary([ref])
                return next(i for i in data["items"] if i["id"] == "urn:Desk")["bfoBucket"]

            self.assertEqual(
                await desk("example:Things.ttl"), "http://purl.obolibrary.org/obo/BFO_0000040"
            )
            self.assertEqual(
                await desk("example:Events.ttl"), "http://purl.obolibrary.org/obo/BFO_0000015"
            )
            self.assertEqual(
                await desk("example:Things.ttl"), "http://purl.obolibrary.org/obo/BFO_0000040"
            )

    async def test_unresolved_and_entity_only_buckets_are_not_cached(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "example" / "ontologies" / "modules" / "Loose.ttl"
            path.parent.mkdir(parents=True)
            path.write_text("""@prefix owl: <http://www.w3.org/2002/07/owl#> .
                @prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
                <urn:loose> a owl:Ontology .
                <urn:Orphan> a owl:Class ; rdfs:subClassOf <urn:Nowhere> .
                <urn:Vague> a owl:Class ; rdfs:subClassOf <http://purl.obolibrary.org/obo/BFO_0000001> .
            """)
            data = await service_for([path]).workspace_dictionary(["example:Loose.ttl"])
            buckets = {
                item["id"]: item["bfoBucket"] for item in data["items"] if item["type"] == "entity"
            }
            self.assertIsNone(buckets["urn:Orphan"])
            self.assertEqual(buckets["urn:Vague"], "http://purl.obolibrary.org/obo/BFO_0000001")
            self.assertEqual(self.cache.data, {})

    async def test_process_slices_of_a_consolidated_ontology(self):
        with TemporaryDirectory() as directory:
            module = Path(directory) / "example"
            slices = module / "ontologies" / "processes"
            slices.mkdir(parents=True)
            prefixes = """@prefix owl: <http://www.w3.org/2002/07/owl#> .
                @prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
                @prefix dc: <http://purl.org/dc/terms/> .
                @prefix ex: <urn:ex:> .
            """
            (slices / "WorkProcess.ttl").write_text(
                prefixes
                + """
                ex:WorkProcess a owl:Ontology ; dc:title "Work Process Ontology"@en .
                ex:Work a owl:Class ; rdfs:subClassOf
                    [ a owl:Restriction ; owl:onProperty ex:occursIn ; owl:someValuesFrom ex:Site ] .
                ex:Person rdfs:subClassOf
                    [ a owl:Restriction ; owl:onProperty ex:hasDesk ; owl:someValuesFrom ex:Desk ] .
            """
            )
            # Present on disk but not consolidated: never reported.
            (slices / "Draft.ttl").write_text(prefixes + "ex:Draft a owl:Ontology .")
            path = module / "ontologies" / "modules" / "Example.ttl"
            path.parent.mkdir(parents=True)
            path.write_text(
                prefixes
                + """
                ex:Example a owl:Ontology .
                # >>> onto2py:consolidated-processes >>>
                #    Process slice: urn:ex:WorkProcess
                #    Source: ontologies/processes/WorkProcess.ttl
                # <<< onto2py:consolidated-processes <<<
            """
            )
            plain = module / "ontologies" / "modules" / "Plain.ttl"
            plain.write_text(prefixes + "ex:Plain a owl:Ontology .")
            service = service_for([path, plain])
            [work] = await service.process_slices(str(path), None)
            self.assertEqual(work["id"], "urn:ex:WorkProcess")
            self.assertEqual(work["name"], "Work Process Ontology")
            self.assertEqual(work["classes"], ["urn:ex:Person", "urn:ex:Work"])
            self.assertEqual(
                sorted(map(tuple, (r.values() for r in work["restrictions"]))),
                [
                    ("urn:ex:Person", "urn:ex:hasDesk", "urn:ex:Desk"),
                    ("urn:ex:Work", "urn:ex:occursIn", "urn:ex:Site"),
                ],
            )
            self.assertEqual(await service.process_slices(str(plain), None), [])
            # Only files the workspace catalog admits.
            self.assertEqual(await service.process_slices(str(path), []), [])

    async def test_abi_process_catalog_contains_system_and_all_processes(self):
        import naas_abi

        ontologies = Path(naas_abi.__file__).parent / "ontologies"
        manifest = json.loads(
            (ontologies / "processes" / "process_ledger_manifest.json").read_text()
        )
        slices = [ontologies / "processes" / name for name in manifest["files"]]
        consolidated = ontologies / "modules" / "NaasAbiOntology.ttl"
        service = service_for([*slices, consolidated])
        # The slices are not listed; their consolidation carries the whole ledger.
        files = await service.list_ontology_files()
        self.assertEqual([Path(item.path) for item in files], [consolidated])
        data = await service.workspace_dictionary(["naas_abi:" + consolidated.name])
        self.assertEqual(data["errors"], [])
        self.assertEqual(data["file_count"], 1)
        self.assertEqual(data["loaded_file_count"], 1)
        systems = [term for term in data["items"] if term["systemViewKind"] == "system"]
        self.assertEqual(
            [term["id"] for term in systems], ["http://ontology.naas.ai/abi/LedgerProcess"]
        )
        self.assertEqual(sum(term["systemViewKind"] == "subsystem" for term in data["items"]), 9)
        self.assertEqual(sum(bool(term["processLedger"]) for term in data["items"]), 37)


if __name__ == "__main__":
    unittest.main()


class TestFiatBoundaryBucket(unittest.TestCase):
    """A fiat point is no site in BFO, but the 7 buckets file it under WHERE."""

    def test_geospatial_position_is_filed_under_site(self) -> None:
        from rdflib import Graph

        graph = Graph().parse(
            data="""
            @prefix owl: <http://www.w3.org/2002/07/owl#> .
            @prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
            @prefix bfo: <http://purl.obolibrary.org/obo/> .
            @prefix abi: <http://ontology.naas.ai/abi/> .
            abi:GeospatialPosition a owl:Class ; rdfs:subClassOf bfo:BFO_0000147 .
            bfo:BFO_0000147 rdfs:subClassOf bfo:BFO_0000140 .
            bfo:BFO_0000140 rdfs:subClassOf bfo:BFO_0000141 .
            """,
            format="turtle",
        )
        site = "http://purl.obolibrary.org/obo/BFO_0000029"
        position = "http://ontology.naas.ai/abi/GeospatialPosition"
        self.assertEqual(ontology_service_module._bfo_bucket(graph, position), site)
        self.assertEqual(ontology_service_module._find_bfo_ancestor(graph, position), site)
