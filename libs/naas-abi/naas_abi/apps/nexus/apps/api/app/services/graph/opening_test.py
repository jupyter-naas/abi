"""What "My graphs" opens on (#2347), over graphs of any size and any number."""

from __future__ import annotations

from typing import Any

from naas_abi.apps.nexus.apps.api.app.services.graph.opening import OPENING_CARDS, opening
from naas_abi.apps.nexus.apps.api.app.services.identity_graph.iris import ABI, NEXUS
from rdflib import OWL, RDF, RDFS, Dataset, Literal, URIRef

ACCESS, CONTENTS, SCHEMA = "urn:access", "urn:contents", "urn:schema"
ME = URIRef("urn:me")


class World:
    def __init__(self) -> None:
        self.store = Dataset()

    def card(self, graph: str, uri: str, kind: URIRef, label: str) -> URIRef:
        node = URIRef(uri)
        target = self.store.graph(URIRef(graph))
        target.add((node, RDF.type, kind))
        target.add((node, RDF.type, OWL.NamedIndividual))
        target.add((node, RDFS.label, Literal(label)))
        return node

    def link(self, graph: str, source: URIRef, name: URIRef, target: URIRef) -> None:
        self.store.graph(URIRef(graph)).add((source, name, target))

    def member_of(self, workspace: str) -> URIRef:
        """The person, a member of ``workspace``, as their access graph says it."""
        space = self.card(ACCESS, f"urn:ws:{workspace}", NEXUS.Workspace, workspace)
        role = self.card(ACCESS, f"urn:role:{workspace}", NEXUS.WorkspaceMemberRole, "member")
        added = self.card(ACCESS, f"urn:add:{workspace}", NEXUS.AddUserToWorkspace, "added")
        self.link(ACCESS, role, NEXUS.inheresIn, ME)
        self.link(ACCESS, added, NEXUS.hasParticipant, ME)
        self.link(ACCESS, added, NEXUS.realizes, role)
        self.link(ACCESS, added, NEXUS.occursInWorkspace, space)
        return role

    def open(self, *graphs: str, limit: int = OPENING_CARDS) -> dict[str, Any]:
        return opening(self.store, list(graphs or (ACCESS,)), str(ME), SCHEMA, limit)


def world() -> World:
    found = World()
    found.card(ACCESS, str(ME), NEXUS.Person, "Alice")
    return found


def drawn(result: dict[str, Any]) -> set[str]:
    return {card["uri"] for card in result["items"]}


def apart(result: dict[str, Any]) -> set[str]:
    """The cards the links drawn do not lead to from the person."""
    found, todo = set(), [str(ME)]
    while todo:
        uri = todo.pop()
        found.add(uri)
        for link in result["relations"]:
            ends = {link["source"], link["target"]}
            if uri in ends:
                todo += ends - found
    return drawn(result) - found


def test_it_opens_on_the_person_and_two_steps_around_them() -> None:
    w = world()
    role = w.member_of("alpha")
    group = w.card(ACCESS, "urn:group", ABI.IAMGroup, "Alpha admins")
    w.link(ACCESS, role, ABI.isGrantedThrough, group)
    policy = w.card(ACCESS, "urn:policy", ABI.IAMPolicy, "Three steps away")
    w.link(ACCESS, group, ABI.holdsPolicy, policy)

    result = w.open()

    assert result["items"][0]["label"] == "Alice"
    assert drawn(result) == {str(ME), "urn:ws:alpha", str(role), "urn:add:alpha", str(group)}
    assert not apart(result) and not result["truncated"]


def test_what_a_card_leads_to_waits_for_it_to_be_opened() -> None:
    w = world()
    role = w.member_of("alpha")
    for name, kind in (
        (ABI.grantsPermission, ABI.Permission),
        (ABI.opensService, ABI.Service),
        (ABI.isGrantedBy, ABI.IAMPolicy),
        (NEXUS.createdAt, ABI.TemporalInstant),
    ):
        w.link(ACCESS, role, name, w.card(ACCESS, f"urn:later:{kind}", kind, "later"))

    result = w.open()

    assert not {uri for uri in drawn(result) if uri.startswith("urn:later")}
    # Nothing of what it opens on is missing: opening the role says there is more.
    assert not result["truncated"]


def test_the_same_iri_in_two_graphs_is_one_card() -> None:
    """How the graph of a person's contents joins: it names them, and their workspace, by the
    IRIs their access graph gives them."""
    w = world()
    w.member_of("alpha")
    talk = w.card(CONTENTS, "urn:talk", NEXUS.Conversation, "Budget")
    w.link(CONTENTS, talk, NEXUS.hasParticipant, ME)
    w.link(CONTENTS, talk, NEXUS.occursInWorkspace, URIRef("urn:ws:alpha"))
    # Said by both graphs: one link.
    w.link(CONTENTS, URIRef("urn:role:alpha"), NEXUS.inheresIn, ME)

    for graphs in ((ACCESS, CONTENTS), (CONTENTS, ACCESS)):
        result = w.open(*graphs)
        cards = {card["uri"]: card for card in result["items"]}
        assert len(cards) == len(result["items"]) and str(talk) in cards
        # The contents only name them: they are described where they are defined.
        assert (cards[str(ME)]["label"], cards["urn:ws:alpha"]["label"]) == ("Alice", "alpha")
        assert cards["urn:ws:alpha"]["graph_uri"] == ACCESS
        links = [(r["source"], r["predicate"], r["target"]) for r in result["relations"]]
        assert len(links) == len(set(links))
        assert (str(talk), str(NEXUS.occursInWorkspace), "urn:ws:alpha") in links
        assert not apart(result)


def test_a_person_with_thousands_of_contents_keeps_their_access_in_sight() -> None:
    w = world()
    w.member_of("alpha")
    for number in range(3_000):
        talk = w.card(CONTENTS, f"urn:a-talk:{number}", NEXUS.Conversation, str(number))
        w.link(CONTENTS, talk, NEXUS.hasHost, ME)

    result = w.open(ACCESS, CONTENTS)

    assert len(result["items"]) <= OPENING_CARDS and result["truncated"]
    assert {"urn:ws:alpha", "urn:role:alpha"} < drawn(result)
    assert not apart(result)


def test_a_person_of_many_workspaces_opens_on_some_of_them() -> None:
    w = world()
    for number in range(40):
        role = w.member_of(f"{number:02}")
        policy = w.card(ACCESS, f"urn:policy:{number:02}", ABI.IAMPolicy, "policy")
        w.link(ACCESS, role, ABI.isGrantedBy, policy)

    result = w.open()

    assert len(result["items"]) <= OPENING_CARDS and result["truncated"]
    kinds = [card["class_uri"] for card in result["items"]]
    assert kinds.count(str(NEXUS.Workspace)) == 12
    assert not apart(result)


def test_a_person_without_a_graph_yet_opens_on_nothing() -> None:
    assert world().open("urn:not-written")["items"] == []
    assert opening(Dataset(), [], str(ME), SCHEMA)["items"] == []
