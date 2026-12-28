"""The work agents' tools: one for each coordinator and Master operation of the table, with a name the model APIs
take, the operation's text, and a schema whose arguments are those the domain reads."""

import inspect
import re

import pytest

from naas_abi_core.services.agent_session.McpKeyPorts import WORK_TOOLS
from naas_abi_core.services.work.coordinators.domain import ops as coordinator_ops
from naas_abi_core.services.work.master.domain import master as master_domain
from naas_abi_core.services.work.runs.domain.agent_tools import (
    COORDINATOR,
    GROUPS,
    MASTER,
    NAME,
    RUN_TASK,
    TASK_TOOLS,
    TOOLS,
    group_tools,
    tool_name,
    tool_names,
)
from naas_abi_core.services.work.runs.domain.operations import OPERATIONS


def test_each_coordinator_and_master_operation_has_one_tool():
    operations = {name for name in OPERATIONS if name.split(".")[0] in GROUPS}

    assert {tool.operation for tool in TOOLS.values()} == operations
    assert len(TOOLS) == len(operations)


def test_a_tools_name_is_what_the_model_apis_take_and_is_its_operations():
    for name, tool in TOOLS.items():
        assert NAME.fullmatch(name), name
        assert name == tool_name(tool.operation)
        assert re.fullmatch(r"[a-z_]+", name), name
    assert tool_name("coordinator.master-ask") == "coordinator_master_ask"
    assert tool_name("master.coordinator-send") == "master_coordinator_send"


def test_a_tools_text_is_its_operations():
    for tool in TOOLS.values():
        assert tool.description == OPERATIONS[tool.operation]


def test_each_task_operation_with_a_tool_has_one_and_no_profile_group_gives_it():
    """All but `task.land` (landing is the work service's) and the secrets; the session key names the same tools."""
    operations = {name for name in OPERATIONS if name.startswith("task.")}

    assert {t.operation for t in TASK_TOOLS.values()} == operations - {"task.land"}
    assert tuple(TASK_TOOLS) == tuple(sorted(TASK_TOOLS, key=WORK_TOOLS.index))
    assert set(TASK_TOOLS) == set(WORK_TOOLS)
    assert RUN_TASK not in GROUPS and not set(TASK_TOOLS) & set(TOOLS)
    for name, tool in TASK_TOOLS.items():
        assert NAME.fullmatch(name) and name == tool_name(tool.operation)
        assert tool.description == OPERATIONS[tool.operation]


def test_a_task_tool_takes_a_text_as_long_as_a_plan():
    move, split = TASK_TOOLS["task_move"], TASK_TOOLS["task_split"]

    assert split.arguments({"plan": "x" * 200_000})
    with pytest.raises(ValueError, match="plan: at most 200000"):
        split.arguments({"plan": "x" * 200_001})
    with pytest.raises(ValueError, match="stage: at most 32000"):
        move.arguments({"stage": "x" * 32_001})


def test_a_schema_is_an_object_of_named_arguments_that_it_requires_among_them():
    for tool in (*TOOLS.values(), *TASK_TOOLS.values()):
        schema = tool.parameters
        assert schema["type"] == "object" and schema["additionalProperties"] is False
        assert set(schema.get("required", ())) <= set(schema["properties"]), tool.name
        for argument, spec in schema["properties"].items():
            assert re.fullmatch(r"[a-z]+", argument), (tool.name, argument)
            assert spec.get("description") or spec.get("enum"), (tool.name, argument)


def test_each_argument_is_one_the_domain_reads():
    """Every argument name a schema gives is read by the domain's code (`args.get("x")`, `_number(args, "x", ...)`)."""
    source = "\n".join(
        inspect.getsource(module)
        for module in (
            coordinator_ops,
            master_domain,
            inspect.getmodule(coordinator_ops.Threads),
        )
    )
    read = set(re.findall(r"""args(?:\.get\(|\[)\s*["']([a-z]+)["']""", source))
    read |= set(re.findall(r"""_number\(\s*args,\s*["']([a-z]+)["']""", source))
    read |= set(re.findall(r"""_optional\(\s*args,\s*["']([a-z]+)["']""", source))
    for tool in TOOLS.values():
        for argument in tool.parameters["properties"]:
            assert argument in read, (tool.name, argument)


def test_the_masters_coordinator_tools_fix_their_action():
    assert TOOLS["master_coordinator_list"].verb == "coordinator"
    assert TOOLS["master_coordinator_list"].arguments({}) == {"action": "list"}
    sent = TOOLS["master_coordinator_send"].arguments({"target": "acme", "text": "Hi"})
    assert sent == {"target": "acme", "text": "Hi", "action": "send"}
    # A call never gives the action itself.
    with pytest.raises(ValueError, match="Unknown arguments: action"):
        TOOLS["master_coordinator_send"].arguments(
            {"target": "acme", "text": "Hi", "action": "list"}
        )
    assert TOOLS["coordinator_add_subtask"].verb == "add-subtask"


def test_groups_and_names_in_a_text():
    assert {t.group for t in group_tools(COORDINATOR)} == {COORDINATOR}
    assert {t.group for t in group_tools(MASTER)} == {MASTER}
    text = "Run `coordinator_status`, then `coordinator_master_ask` and `master_coordinator_send`; the master_ plan."

    assert tool_names(text) == {
        "coordinator_status",
        "coordinator_master_ask",
        "master_coordinator_send",
    }


@pytest.mark.parametrize(
    "name, given, wrong",
    [
        ("coordinator_show", {}, "Missing: task"),
        ("coordinator_show", {"task": "44"}, "task: integer"),
        ("coordinator_show", {"task": True}, "task: integer"),
        ("coordinator_show", {"task": 0}, "task: at least 1"),
        ("coordinator_show", {"task": 4, "id": 5}, "Unknown arguments: id"),
        ("coordinator_log", {"limit": 500}, "limit: at most 200"),
        (
            "coordinator_ask",
            {"task": 4, "steps": [], "reason": "r"},
            "steps: at least 1",
        ),
        (
            "coordinator_ask",
            {"task": 4, "steps": [1], "reason": "r"},
            r"steps \(each\): string",
        ),
        ("coordinator_note", {"task": 4, "text": "x" * 32_001}, "text: at most"),
        ("master_api", {"method": "TRACE", "path": "/api"}, "method: one of"),
    ],
)
def test_a_call_s_arguments_are_checked_against_its_schema(name, given, wrong):
    with pytest.raises(ValueError, match=wrong):
        TOOLS[name].arguments(given)


def test_a_call_s_good_arguments_pass_with_the_tool_s_fixed_ones():
    assert TOOLS["coordinator_show"].arguments({"task": 44}) == {"task": 44}
    assert TOOLS["master_coordinator_log"].arguments({"target": "web", "limit": 5}) == {
        "target": "web",
        "limit": 5,
        "action": "log",
    }
    assert TOOLS["master_api"].arguments(
        {"method": "POST", "path": "/api/work/tasks/4/notes", "body": {"body": [1]}}
    )["body"] == {"body": [1]}
    assert TOOLS["master_tasks"].arguments({"project": "web"}) == {"project": "web"}
