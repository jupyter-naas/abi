# External viewer: a level below Viewer, for a client's people on a portal

- **Status:** Accepted
- **Date:** 2026-12-17
- **Issue:** jupyter-naas/abi#2047. Builds on `20261120_access_levels_and_groups.md` (levels as groups, a workspace's offer as its bound). Asked for by ForvisMazarsAI/bob#2208 (client portals in front of Nexus).

## Context

A client portal puts a client's people in front of one agent of a workspace (and possibly one app), through Nexus's chat or its OpenAI gateway (`/api/v1/chat/completions?workspace_id=W`). Those people should see nothing else of the workspace: not its members, datasets, graph, ontology, search, tasks, maps or vectors.

The two levels that exist both come with a built-in role. "Viewers" holds `builtin.viewer` at `${my workspaces}`, which reads every type of the workspace, members included, and a platform companion that lists every module. There is no level that gives less than that.

The bound of a level (W's offer, "<W> access") narrows only what a policy attached at `${my workspaces}` allows. An offer names modules, features, search sources, ontologies and models. It names no Nexus action. So a customer policy that allows `nexus:GetWorkspace` or `nexus:ListConversations` at `${my workspaces}` is cut entirely by every workspace's bound (checked on a real IAM: the features pass, the actions do not). Only the built-in roles carry Nexus actions there, and they are not bounded.

## Decision

1. **A third level, External viewer** (`levels.EXTERNAL_VIEWER = "external_viewer"`), below Viewer. Its level group "External viewers" holds:
   - "External viewer access" at `${my workspaces}`, bounded by "<W> access" like the other levels. It holds the features chat, files and apps (`feature_flags.level_features.external_viewer`) and the chat models statement. It names no instance (`LEVEL_INSTANCES` is empty).
   - The member model sets, unscoped (`model_sets.level_model_policy_ids`).
   - "External viewer platform access", unscoped. These are the discovery rows of a Member's platform companion (core `roles.PLATFORM_TYPES`) narrowed to agents, apps, models and one's own runs: list, invoke and follow an agent, open an app, chat with a module's model. Not the modules' list, nor a workflow. A remote agent and an app need it at the platform. Which agent and app is decided first, by the portal's module scope at W.
   - No built-in role, so nothing of `builtin.viewer` and no platform companion.
2. **The explicit actions come from a portal group**, attached at W, where no bound cuts them. A portal is a group the workspace owns, "<W> portal <name>" (`portals.py`). It holds two policies at W:
   - "Portal access", the platform's, written once. It allows `nexus:GetWorkspace`, one's own conversations, and Workspace Files read, in both halves: the `nexus` actions and the object storage's reads of the workspace drive. The action list is derived from the catalogs (`levels.portal_conversation_actions`, `portal_file_actions`, `given_files.OBJECT_READ_ACTIONS`) and tested. Putting a file into a conversation is left out, because it writes to My Files, which an External viewer does not hold.
   - "<W> portal <name>", W's own. It allows `module:UseAgent` on the portal's agent and `module:OpenApp` on its app. Both must be in W's offer: a portal adds no module to a workspace.
   Each action still needs its feature, which the level gives within W's offer.
3. **People join through the people flows.** Joining a portal is a capability seat of W (`Memberships.take_seat`), checked as the asking person and audited. Someone with no level is also put in W at the External viewer level. Admin routes are `GET/POST /api/workspaces/{id}/portals` and `PUT/DELETE /api/workspaces/{id}/portals/{portal}/members/{user}`.
4. **A level like the others.** Every place a level is chosen or changed takes External viewer, to and from Viewer and Member, and audits the change the same way: memberships, people, iam_admin roles, the member routes, the configuration and `config.users.yaml`. Its role at a container reads "viewer" (the lowest role). A workspace admin is a Member, so an External viewer administers nothing. A container still on the roles of before cannot take an External viewer.
5. **Gateway chats are the person's conversations.** Each gateway turn is recorded, after the answer, as the caller's Nexus conversation `openai-<chat id>` in the workspace the turn is decided in (`openai_gateway/conversations.py`). It holds the user's message and the assistant's answer, without the marker. It is recorded only where the caller may `SendMessage`, and never into another person's or another workspace's conversation. If recording fails, the gateway's response stays the same.

## Consequences

- A client sees only their portal: one agent, one app, the workspace's files and their own chats. A second portal of the same workspace is a second group, and a person in both sees both.
- An External viewer is invoked at the platform as widely as a Member (`discovery:InvokeAgent` on `agent/*`). Nexus narrows that first, by `module:UseAgent` at W. A caller that reaches the engine's bus directly with an External viewer's identity is held only by the discovery check.
- "Portal access" is attached at W and so is not bounded by W's offer. It holds only reads of W and one's own conversations, and each action still needs its feature from the bounded level policy, so a workspace whose offer drops chat or files closes them for its portals too.
- The Nexus catalog does not change (no new action or type). Three new platform policies and one level group are made at the next start (`ensure_levels`).
