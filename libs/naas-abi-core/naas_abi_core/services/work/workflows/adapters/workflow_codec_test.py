import json
from dataclasses import replace

import pytest

from naas_abi_core.services.work.workflows.adapters.workflow_codec import decode, encode
from naas_abi_core.services.work.workflows.domain.models import InvalidWorkflow, Recipe
from naas_abi_core.services.work.workflows.domain.standard import (
    DEFAULT_RECIPES,
    standard,
)

STANDARD = standard(
    1,
    2,
    {**DEFAULT_RECIPES, "review": Recipe("codex", "gpt-6.1-sol", "high", "Be terse.")},
    3,
)


def test_a_workflow_round_trips_through_json():
    assert decode(json.loads(json.dumps(encode(STANDARD))), 1) == STANDARD


def test_a_workflow_says_whose_it_is_and_what_is_sent_back_never_changes_it():
    """Its owner is the API's to keep: the editor sends the whole workflow back, owner and all."""
    data = encode(replace(STANDARD, owner_id=3))

    assert data["owner_id"] == 3
    assert decode(data, 1).owner_id is None


def test_a_workflow_sends_the_version_it_was_read_at_and_an_edit_sends_it_back():
    data = encode(replace(STANDARD, version=4))

    assert data["version"] == 4
    assert decode(data, 1).version == 4
    assert decode({k: v for k, v in data.items() if k != "version"}, 1).version == 0


def test_the_column_that_opens_a_pull_request_says_so():
    data = encode(STANDARD)

    assert [column["id"] for column in data["columns"] if column["pull_request"]] == [
        "qa"
    ]
    assert decode(data, 1).column("qa").pull_request is True
    assert (
        decode({"name": "x", "columns": [{"id": "d", "label": "D"}]}, 1)
        .columns[0]
        .pull_request
        is False
    )


def test_the_incoming_column_says_so_and_is_off_when_left_out():
    data = encode(STANDARD)

    assert [column["id"] for column in data["columns"] if column["incoming"]] == [
        "incoming"
    ]
    assert decode(data, 1).column("incoming").incoming is True
    assert (
        decode({"name": "x", "columns": [{"id": "d", "label": "D"}]}, 1)
        .columns[0]
        .incoming
        is False
    )
    with pytest.raises(
        InvalidWorkflow, match="Column 1: incoming must be true or false."
    ):
        decode(
            {"name": "x", "columns": [{"id": "d", "label": "D", "incoming": "yes"}]}, 1
        )


def test_edges_say_from_and_to_and_agents_their_recipe():
    data = encode(STANDARD)

    assert data["edges"][2] == {
        "from": "ready",
        "to": "in_progress",
        "by": "you",
        "note": False,
        "approves": False,
        "limit": None,
    }
    assert data["columns"][4]["agents"] == [
        {
            "id": "review",
            "label": "Review",
            "role": "reviews",
            "start": "on_entry",
            "recipe": {
                "provider": "codex",
                "model": "gpt-6.1-sol",
                "effort": "high",
                "prompt": "Be terse.",
            },
        }
    ]
    assert {
        key: data[key]
        for key in (
            "id",
            "name",
            "send_back_limit",
            "subtasks",
            "go",
            "final_review",
            "start",
            "default",
        )
    } == {
        "id": 1,
        "name": "Standard",
        "send_back_limit": 3,
        "subtasks": 2,
        "go": "in_progress",
        "final_review": "review",
        "start": None,
        "default": True,
    }


def test_a_helper_is_a_role_of_its_own_in_json():
    data = encode(STANDARD)
    qa = data["columns"][6]["agents"][0]

    assert (qa["role"], qa["start"]) == ("helps", "on_entry")
    assert (
        decode(json.loads(json.dumps(data)), 1).column("qa").agents[0].role.value
        == "helps"
    )


def test_left_out_fields_take_their_defaults():
    workflow = decode(
        {
            "name": "Lean",
            "columns": [
                {
                    "id": "done",
                    "label": "Done",
                    "agents": [
                        {
                            "id": "a",
                            "label": "A",
                            "role": "reviews",
                            "recipe": {"provider": "claude"},
                        }
                    ],
                }
            ],
        },
        7,
    )

    assert (
        workflow.id == 7
        and workflow.edges == ()
        and workflow.send_back_limit == 5
        and workflow.default is False
    )
    assert workflow.columns[0].landing_refusal_limit == 3 and workflow.columns[
        0
    ].agents[0].recipe == Recipe("claude")


@pytest.mark.parametrize(
    "data, message",
    [
        ([], "The workflow must be an object."),
        ({"columns": []}, "The workflow needs name."),
        ({"name": 3, "columns": []}, "The workflow: name must be text."),
        ({"name": "x", "columns": {}}, "The workflow: columns must be a list."),
        (
            {"name": "x", "columns": [], "send_back_limit": True},
            "The workflow: send_back_limit must be a whole number.",
        ),
        (
            {"name": "x", "columns": [], "default": "yes"},
            "The workflow: default must be true or false.",
        ),
        ({"name": "x", "columns": ["done"]}, "Column 1 must be an object."),
        ({"name": "x", "columns": [{"id": "done"}]}, "Column 1 needs label."),
        (
            {
                "name": "x",
                "columns": [
                    {
                        "id": "d",
                        "label": "D",
                        "agents": [
                            {
                                "id": "a",
                                "label": "A",
                                "role": "boss",
                                "recipe": {"provider": "claude"},
                            }
                        ],
                    }
                ],
            },
            "Column 1, agent 1: role must be plans, builds, reviews, helps or lands.",
        ),
        (
            {
                "name": "x",
                "columns": [
                    {
                        "id": "d",
                        "label": "D",
                        "agents": [{"id": "a", "label": "A", "role": "lands"}],
                    }
                ],
            },
            "Column 1, agent 1 needs recipe.",
        ),
        (
            {
                "name": "x",
                "columns": [
                    {
                        "id": "d",
                        "label": "D",
                        "agents": [
                            {
                                "id": "a",
                                "label": "A",
                                "role": "lands",
                                "recipe": {"model": "m"},
                            }
                        ],
                    }
                ],
            },
            "Column 1, agent 1's recipe needs provider.",
        ),
        (
            {
                "name": "x",
                "columns": [],
                "edges": [{"from": "a", "to": "b", "by": "me"}],
            },
            "Edge 1: by must be agents or you.",
        ),
        ({"name": "x", "columns": [], "edges": [{"from": "a"}]}, "Edge 1 needs to."),
    ],
)
def test_shapes_it_can_t_read_are_refused_in_words(data, message):
    with pytest.raises(InvalidWorkflow) as refusal:
        decode(data, 1)
    assert str(refusal.value) == message
