import tempfile
from io import StringIO
from pathlib import Path
from unittest.mock import patch

import pytest
import rdflib
import requests
from naas_abi_core.utils.onto2py.onto2py import is_stale, onto2py
from pydantic import ValidationError

# Generated modules go to a temp dir, never the directory pytest runs from.
GENERATED_DIR = Path(tempfile.mkdtemp(prefix="onto2py_test_"))


def ttl_to_module(ttl_file, module_name):
    # Generate Python code from TTL
    python_code = onto2py(ttl_file)

    module_path = GENERATED_DIR / f"{module_name}.py"
    module_path.write_text(python_code)

    import importlib.util

    spec = importlib.util.spec_from_file_location(module_name, module_path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    return module


def test_cco_to_py():
    """Test conversion of CCO ontology to Python classes"""
    response = requests.get(
        "https://raw.githubusercontent.com/CommonCoreOntology/CommonCoreOntologies/refs/heads/develop/src/cco-merged/CommonCoreOntologiesMerged.ttl"
    )

    assert response.status_code == 200, f"Failed to fetch TTL file: {response.text}"

    ttl_file = StringIO(response.text)
    module = ttl_to_module(ttl_file, "cco_merged")

    e = module.Ont00000671()
    assert e.rdf().serialize(format="turtle") == e.rdf().serialize(format="turtle")


def test_bfo_to_py():
    """Test conversion of BFO core ontology to Python classes"""
    response = requests.get(
        "https://raw.githubusercontent.com/BFO-ontology/BFO-2020/refs/heads/master/src/owl/bfo-core.ttl"
    )

    assert response.status_code == 200, f"Failed to fetch TTL file: {response.text}"

    ttl_file = StringIO(response.text)

    # Generate Python code from TTL
    python_code = onto2py(ttl_file)

    module_path = GENERATED_DIR / "bfo-core.py"
    module_path.write_text(python_code)

    import importlib.util

    spec = importlib.util.spec_from_file_location("bfo_core", module_path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    # Verify we got some generated code
    assert python_code, "No Python code was generated"
    assert "class" in python_code, "No classes found in generated code"
    assert "BaseModel" in python_code, "Pydantic BaseModel missing"

    print("Generated Python code:")
    print("=" * 50)
    print(python_code)
    print("=" * 50)

    module.BFO_0000001()


def test_simple_ttl():
    """Test with a simple TTL example"""
    simple_ttl = """@prefix ex: <http://example.org/> .
@prefix owl: <http://www.w3.org/2002/07/owl#> .
@prefix rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
@prefix xsd: <http://www.w3.org/2001/XMLSchema#> .

# Define classes
ex:Person rdf:type owl:Class ;
    rdfs:label "Person" ;
    rdfs:comment "A human being" .

ex:Organization rdf:type owl:Class ;
    rdfs:label "Organization" ;
    rdfs:comment "A group or institution" .

# Define properties
ex:hasName rdf:type owl:DatatypeProperty ;
    rdfs:domain ex:Person ;
    rdfs:range xsd:string ;
    rdfs:label "has name" .

ex:hasAge rdf:type owl:DatatypeProperty ;
    rdfs:domain ex:Person ;
    rdfs:range xsd:integer ;
    rdfs:label "has age" .

ex:worksFor rdf:type owl:ObjectProperty ;
    rdfs:domain ex:Person ;
    rdfs:range ex:Organization ;
    rdfs:label "works for" .
"""

    ttl_file = StringIO(simple_ttl)
    python_code = onto2py(ttl_file)

    print("Generated Python code from simple TTL:")
    print("=" * 50)
    print(python_code)
    print("=" * 50)

    # Verify expected content
    assert "class Person(RDFEntity):" in python_code
    assert "class Organization(RDFEntity):" in python_code
    assert "hasName: Optional[str] = Field(default=None)" in python_code
    assert "hasAge: Optional[int] = Field(default=None)" in python_code
    assert "worksFor: Optional[Organization] = Field(default=None)" in python_code


def test_shacl_ttl():
    """Test with a TTL example using SHACL constraints"""
    shacl_ttl = """@prefix ex: <http://example.org/> .
@prefix owl: <http://www.w3.org/2002/07/owl#> .
@prefix rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
@prefix sh: <http://www.w3.org/ns/shacl#> .
@prefix xsd: <http://www.w3.org/2001/XMLSchema#> .

# Define classes
ex:Person rdf:type owl:Class ;
    rdfs:label "Person" ;
    rdfs:comment "A human being" .

ex:Pet rdf:type owl:Class ;
    rdfs:label "Pet" ;
    rdfs:comment "A domesticated animal kept for companionship" .

ex:PetOwner rdf:type owl:Class ;
    rdfs:subClassOf ex:Person ;
    rdfs:label "Pet Owner" ;
    rdfs:comment "A person who owns a pet" .

# Define data properties
ex:hasName rdf:type owl:DatatypeProperty ;
    rdfs:domain ex:Person ;
    rdfs:range xsd:string ;
    rdfs:label "has name" .

ex:hasAge rdf:type owl:DatatypeProperty ;
    rdfs:domain ex:Person ;
    rdfs:range xsd:integer ;
    rdfs:label "has age" .

ex:petName rdf:type owl:DatatypeProperty ;
    rdfs:domain ex:Pet ;
    rdfs:range xsd:string ;
    rdfs:label "pet name" .

# Define object properties
ex:hasPet rdf:type owl:ObjectProperty ;
    rdfs:domain ex:PetOwner ;
    rdfs:range ex:Pet ;
    rdfs:label "has pet" .

# SHACL constraints
ex:PersonShape rdf:type sh:NodeShape ;
    sh:targetClass ex:Person ;
    sh:property [
        sh:path ex:hasName ;
        sh:minCount 1 ;
        sh:maxCount 1 ;
        sh:datatype xsd:string
    ] ;
    sh:property [
        sh:path ex:hasAge ;
        sh:minCount 1 ;
        sh:maxCount 1 ;
        sh:datatype xsd:integer ;
        sh:minInclusive 0 ;
        sh:maxInclusive 150
    ] .

ex:PetShape rdf:type sh:NodeShape ;
    sh:targetClass ex:Pet ;
    sh:property [
        sh:path ex:petName ;
        sh:minCount 1 ;
        sh:maxCount 1 ;
        sh:datatype xsd:string
    ] .

ex:PetOwnerShape rdf:type sh:NodeShape ;
    sh:targetClass ex:PetOwner ;
    sh:property [
        sh:path ex:hasPet ;
        sh:minCount 1 ;
        sh:class ex:Pet
    ] .
"""

    ttl_file = StringIO(shacl_ttl)
    python_code = onto2py(ttl_file)

    print("Generated Python code from SHACL TTL:")
    print("=" * 50)
    print(python_code)
    print("=" * 50)

    # Verify expected content
    assert "class Person(RDFEntity):" in python_code
    assert "class Pet(RDFEntity):" in python_code
    assert "class PetOwner(Person, RDFEntity):" in python_code
    assert "hasName: str = Field(...)" in python_code  # Required property
    assert "hasAge: int = Field(...)" in python_code  # Required property
    assert "petName: str = Field(...)" in python_code  # Required property for Pet
    assert "hasPet: Pet = Field(...)" in python_code  # Required property for PetOwner

    import os
    import tempfile

    temp_dir = tempfile.mkdtemp()
    temp_file = os.path.join(temp_dir, "shacl_ttl.py")

    with open(temp_file, "w") as f:
        f.write(python_code)

    # Load the generated code
    import importlib.util

    spec = importlib.util.spec_from_file_location("shacl_ttl", temp_file)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    # assert module.Person.hasName is not None, module.Person
    # assert module.Person.hasAge is not None, module.Person
    # assert module.Pet.petName is not None, module.Pet
    # assert module.PetOwner.hasPet is not None, module.PetOwner

    person = module.Person(hasName="John Doe", hasAge=30)
    print(person)
    assert person.hasName == "John Doe"
    assert person.hasAge == 30

    pet = module.Pet(petName="Fluffy")
    print(pet)
    assert pet.petName == "Fluffy"

    pet_owner = module.PetOwner(hasPet=pet, hasName="John Doe", hasAge=30)
    print(pet_owner)
    assert pet_owner.hasPet == pet

    g = pet_owner.rdf()
    for s, p, o in g:
        print(s, p, o)
    print(g.serialize(format="turtle"))
    # Should have 6 triples: 2 type declarations + 4 property assertions
    # PetOwner: type, hasName, hasAge, hasPet
    # Pet: type, petName
    assert len(list(g)) == 6, list(g)

    # Assert this is raising a validation error
    with pytest.raises(ValidationError):
        module.PetOwner(hasName="John Doe", hasAge=30)


def test_generated_rdf_entity_from_iri():
    """Generated classes can load an instance from an IRI via SPARQL."""
    ontology_ttl = """@prefix ex: <http://example.org/> .
@prefix owl: <http://www.w3.org/2002/07/owl#> .
@prefix rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
@prefix xsd: <http://www.w3.org/2001/XMLSchema#> .

ex:Person rdf:type owl:Class ;
    rdfs:label "Person" .

ex:name rdf:type owl:DatatypeProperty ;
    rdfs:domain ex:Person ;
    rdfs:range xsd:string .

ex:age rdf:type owl:DatatypeProperty ;
    rdfs:domain ex:Person ;
    rdfs:range xsd:integer .
"""
    module = ttl_to_module(StringIO(ontology_ttl), "from_iri_test_module")

    with pytest.raises(ValueError):
        module.Person.from_iri("http://example.org/john")

    data_ttl = """@prefix ex: <http://example.org/> .
@prefix rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .

ex:john rdf:type ex:Person ;
    ex:name "John Doe" ;
    ex:age 42 ;
    rdfs:label "John Doe" .
"""
    graph = rdflib.Graph()
    graph.parse(data=data_ttl, format="turtle")

    module.Person.set_query_executor(graph.query)
    person = module.Person.from_iri("http://example.org/john")

    assert person._uri == "http://example.org/john"
    assert person.name == "John Doe"
    assert person.age == 42
    assert person.label == "John Doe"


def test_object_property_range_owl_class():
    """An object property with rdfs:range owl:Class must not emit a
    forward reference to an undefined `Class` Python class. The value is
    a class IRI, modeled as URIRef|str."""
    ttl = """@prefix ex: <http://example.org/> .
@prefix owl: <http://www.w3.org/2002/07/owl#> .
@prefix rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .

ex:Mention rdf:type owl:Class ;
    rdfs:label "Mention" .

ex:mentionOf rdf:type owl:ObjectProperty ;
    rdfs:domain ex:Mention ;
    rdfs:range owl:Class ;
    rdfs:label "mention of" .
"""

    python_code = onto2py(StringIO(ttl))

    # The generated annotation must not reference an undefined `Class`
    # Python type. owl:Class collapses into URIRef|str.
    assert "Union[URIRef, str]" in python_code
    assert "Class" not in python_code.replace("ClassVar", "").replace(
        "owl:Class", ""
    ).replace("RDFEntity class", "")

    module = ttl_to_module(StringIO(ttl), "owl_class_range")

    # Model builds without NameError; the value is a URI string.
    instance = module.Mention(mention_of=["http://example.org/SomeClass"])
    assert instance.mention_of == ["http://example.org/SomeClass"]


def test_onto2py_skips_parsing_on_unchanged_ttl(tmp_path):
    """When the TTL file hasn't changed, onto2py must not re-parse it.

    The marker line written into the generated .py lets us short-circuit
    before any rdflib work — which is what makes engine boot fast on warm
    starts.
    """
    ttl = tmp_path / "schema.ttl"
    ttl.write_text(
        """@prefix ex: <http://example.org/> .
@prefix owl: <http://www.w3.org/2002/07/owl#> .
@prefix rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .

ex:Widget rdf:type owl:Class ;
    rdfs:label "Widget" ;
    rdfs:comment "A simple test class" .
""",
        encoding="utf-8",
    )

    # First call: must actually parse and generate.
    first = onto2py(str(ttl))
    py_file = ttl.with_suffix(".py")
    assert py_file.exists()
    assert "class Widget" in first

    # Second call with unchanged content: rdflib.Graph.parse must not run.
    with patch("naas_abi_core.utils.onto2py.onto2py.rdflib.Graph.parse") as mock_parse:
        second = onto2py(str(ttl))
    mock_parse.assert_not_called()
    assert "class Widget" in second

    # Editing the TTL should invalidate the cache: the new run must include
    # the freshly added class (proving rdflib actually re-parsed).
    ttl.write_text(
        ttl.read_text(encoding="utf-8")
        + '\nex:Gadget rdf:type owl:Class ; rdfs:label "Gadget" .\n',
        encoding="utf-8",
    )
    third = onto2py(str(ttl))
    assert "class Gadget" in third


def test_is_stale_tells_a_generated_py_from_its_ttl(tmp_path, monkeypatch):
    """``--check`` (``is_stale``): a .py generated from the TTL as it is now is up
    to date, even reformatted; a missing one, or one the TTL moved past, is stale."""
    # About the source hash, not the BFO checks: a bare class is enough.
    monkeypatch.setenv("ABI_SKIP_ONTOLOGY_CHECK", "1")
    ttl = tmp_path / "schema.ttl"
    ttl.write_text(
        """@prefix ex: <http://example.org/> .
@prefix owl: <http://www.w3.org/2002/07/owl#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .

ex:Widget a owl:Class ; rdfs:label "Widget" .
""",
        encoding="utf-8",
    )
    assert is_stale(str(ttl))

    onto2py(str(ttl))
    assert not is_stale(str(ttl))

    py_file = ttl.with_suffix(".py")
    py_file.write_text(py_file.read_text(encoding="utf-8") + "\n# reformatted\n")
    assert not is_stale(str(ttl))

    ttl.write_text(
        ttl.read_text(encoding="utf-8")
        + 'ex:Gadget a owl:Class ; rdfs:label "Gadget" .\n',
        encoding="utf-8",
    )
    assert is_stale(str(ttl))
    assert "class Widget" in py_file.read_text(encoding="utf-8")


# ---------------------------------------------------------------------------
# owl:imports — external base classes
# ---------------------------------------------------------------------------


def _write_base_ttl(path):
    """A minimal base ontology declaring abi:Animal."""
    path.write_text(
        """@prefix abi: <http://example.org/abi/> .
@prefix owl: <http://www.w3.org/2002/07/owl#> .
@prefix rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
@prefix xsd: <http://www.w3.org/2001/XMLSchema#> .

abi:Animal a owl:Class ;
    rdfs:label "Animal" .

abi:species a owl:DatatypeProperty ;
    rdfs:domain abi:Animal ;
    rdfs:range xsd:string ;
    rdfs:label "species" .
""",
        encoding="utf-8",
    )


def test_owl_imports_relative_path_emits_import_not_duplicate(tmp_path):
    """A TTL that owl:imports another TTL by relative path must emit
    `from <module> import <Class>` for the imported class, and the subclass
    must inherit from the imported name — not a regenerated local copy."""
    naas_abi_dir = tmp_path / "naas_abi_core" / "fixtures"
    naas_abi_dir.mkdir(parents=True)

    base_ttl = naas_abi_dir / "BaseOntology.ttl"
    _write_base_ttl(base_ttl)
    # Pre-generate the base so the importer can refer to its .py.
    onto2py(str(base_ttl))

    importer_ttl = naas_abi_dir / "DerivedOntology.ttl"
    importer_ttl.write_text(
        """@prefix : <http://example.org/derived/> .
@prefix abi: <http://example.org/abi/> .
@prefix owl: <http://www.w3.org/2002/07/owl#> .
@prefix rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
@prefix xsd: <http://www.w3.org/2001/XMLSchema#> .

<http://example.org/derived/Ontology> a owl:Ontology ;
    owl:imports <BaseOntology.ttl> .

:Dog a owl:Class ;
    rdfs:label "Dog" ;
    rdfs:subClassOf abi:Animal .

:breed a owl:DatatypeProperty ;
    rdfs:domain :Dog ;
    rdfs:range xsd:string ;
    rdfs:label "breed" .
""",
        encoding="utf-8",
    )

    derived = onto2py(str(importer_ttl))

    # The base class is imported, not redefined.
    assert "from naas_abi_core.fixtures.BaseOntology import Animal" in derived
    assert "class Animal(" not in derived

    # Dog inherits from the imported Animal name.
    assert "class Dog(Animal" in derived

    # Properties from Animal are inherited into Dog so the JSON codec can
    # serialize them on a Dog instance.
    assert '"species"' in derived
    # Dog's own property is present too.
    assert '"breed"' in derived


def test_owl_imports_cache_invalidates_when_imported_ttl_changes(tmp_path):
    """Editing the imported TTL must bust the cache of the importer."""
    naas_abi_dir = tmp_path / "naas_abi_core" / "fixtures"
    naas_abi_dir.mkdir(parents=True)

    base_ttl = naas_abi_dir / "BaseOntology.ttl"
    _write_base_ttl(base_ttl)
    onto2py(str(base_ttl))

    importer_ttl = naas_abi_dir / "DerivedOntology.ttl"
    importer_ttl.write_text(
        """@prefix : <http://example.org/derived/> .
@prefix abi: <http://example.org/abi/> .
@prefix owl: <http://www.w3.org/2002/07/owl#> .
@prefix rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .

<http://example.org/derived/Ontology> a owl:Ontology ;
    owl:imports <BaseOntology.ttl> .

:Dog a owl:Class ;
    rdfs:label "Dog" ;
    rdfs:subClassOf abi:Animal .
""",
        encoding="utf-8",
    )

    first = onto2py(str(importer_ttl))
    assert '"species"' in first

    # Add a new property to the base; rerunning the importer must pick it up.
    base_ttl.write_text(
        base_ttl.read_text(encoding="utf-8")
        + """
abi:weight a owl:DatatypeProperty ;
    rdfs:domain abi:Animal ;
    rdfs:range xsd:decimal ;
    rdfs:label "weight" .
""",
        encoding="utf-8",
    )
    onto2py(str(base_ttl))  # regenerate base

    second = onto2py(str(importer_ttl))
    assert '"weight"' in second, (
        "cache should have invalidated when the imported TTL changed"
    )
