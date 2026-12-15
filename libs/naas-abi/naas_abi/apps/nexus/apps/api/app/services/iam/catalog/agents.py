"""Agents and skills of a workspace."""

from naas_abi.apps.nexus.apps.api.app.services.iam.catalog.dsl import action, rtype
from naas_abi.apps.nexus.apps.api.app.services.iam.catalog.events import identity

TYPES = (rtype("agent"), rtype("skill"))

ACTIONS = (
    # Reading the roster is what the chat picker does for every role: the
    # "agents" feature is the settings section, which only changes them.
    action("ListAgents", "list", "agent"),
    action("GetAgent", "read", "agent"),
    # An agent's configuration (name, prompt, model, the workspace default);
    # there is no on/off switch: who uses an agent is IAM's alone. A workspace
    # agent's prompt is the system prompt of everyone who chats with it, admins
    # included, so writing one is the admins' (audit #904, C1; catalog 26).
    action(
        "CreateAgent",
        "admin",
        "agent",
        feature="agents",
        events=identity("ConfigureWorkspaceAgent"),
    ),
    action(
        "UpdateAgent",
        "admin",
        "agent",
        feature="agents",
        events=identity("ConfigureWorkspaceAgent"),
    ),
    action(
        "DeleteAgent",
        "admin",
        "agent",
        feature="agents",
        events=identity("ConfigureWorkspaceAgent"),
    ),
    # Reconciles the roster with the modules' agents. Every client sends it once
    # per session, so it stays with the members who may write; for a viewer the
    # route answers with the listing alone.
    action("SyncAgents", "write", "agent"),
    # Invoking an agent the workspace built, in chat or through ``/v1``. A
    # module's agent is its module scope instead (``module:UseAgent``).
    action("UseAgent", "read", "agent"),
    action("ListSkills", "list", "skill", feature="skills"),
    action("GetSkill", "read", "skill", feature="skills"),
    action("CreateSkill", "write", "skill", feature="skills"),
    action("UpdateSkill", "write", "skill", feature="skills"),
    action("DeleteSkill", "write", "skill", feature="skills"),
    # A workspace skill is listed in every member's chat: making one, changing
    # or deleting one (its author may still take it back), and widening a
    # personal skill to the workspace, also need this (catalog 26). A personal
    # skill needs only the actions above, and reaches only its author's turns.
    action(
        "ManageWorkspaceSkills",
        "admin",
        "skill",
        feature="skills",
        description="Make, change or delete the workspace's shared skills",
    ),
    # Stamps ``last_used_at`` when a skill is invoked from the chat.
    action("MarkSkillUsed", "write", "skill", feature="skills"),
    action("UseSkill", "read", "skill"),
)
