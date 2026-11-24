# Skills domain - AGENTS.md

## Purpose

A skill is a saved prompt for a recurring task, run in the chat with `/<slug> [args]`. Its scope says who sees
it: `user` (its author alone), `workspace` (every member of its workspace) or `organization` (every workspace of
its organization, each workspace's admins may turn it off there). Chat lists the skills its user may use and
brings a skill's text into a turn (`services/chat/service.py`); the Skills agent's tools write them
(`naas_abi/tools/skills_tools.py`), through this service like the routes.

## Files

| File | Role |
|---|---|
| `port.py` | `SkillRecord`, `SkillCreateInput`, `SkillUpdateInput`, `SkillPersistencePort`, `MAX_PROMPT_CHARS` |
| `service.py` | `SkillService`: slugs, scopes, the author's rights, the admin gates (`may_manage`, `may_share`) |
| `adapters/primary/skills__primary_adapter__FastAPI.py` | `/api/skills`: CRUD, `POST /{id}/use`, `PUT /{id}/workspaces/{ws}` (an organization skill on or off) |
| `adapters/secondary/postgres.py` | SQLAlchemy adapter (PostgreSQL and SQLite) |

## Rules

- **IAM at the route, scope in the service.** The route asks `ListSkills`, `GetSkill`, `CreateSkill`, `UpdateSkill`,
  `DeleteSkill`, `MarkSkillUsed` (member level, the `skills` feature). The service adds what the scope needs, for
  every caller (route and tools):
  - a `user` skill is its author's alone, whatever role anyone holds;
  - a `workspace` skill takes `ManageWorkspaceSkills` in its workspace (admin level) to make, change, turn on or
    off, or to widen a personal skill to; its author may still delete it;
  - an `organization` skill takes `UpdateOrganization` (its admins) the same way;
  - a shared skill (`workspace`, `organization`) is never narrowed to `user`, whoever asks.
- **Someone else's personal skill is not found** (404, as one that does not exist): a 403 told that it
  existed (#904, Bn5).
- **Only a personal skill is ever a system instruction, and only in its creator's turns** (decision below).

## Decision: a person's skill is no instruction in someone else's turn (audit #904, C1)

Every enabled skill's full prompt used to be in the system prompt of every member's turn, with "apply them
proactively", and any member could write or rewrite a workspace skill. A member could so put instructions into an
admin's turn, where the agent holds the admin's tools (roles, invitations).

Decision:

- Writing a workspace skill is the workspace's admins' (`ManageWorkspaceSkills`, catalog 18), an organization skill
  the organization's (as before). A personal skill stays any member's, and applies only to its author.
- The chat's system prompt (and the preamble of in-process agents) carries the instructions of the turn user's own
  **personal** skills only (`scope == "user"` and created by them): nobody else may change one, so its text is
  theirs. Every shared skill (workspace, organization), **its creator's included**, and anyone else's skill is listed
  by slug, name and description (one line each, clipped), under a header saying these are labels, not instructions,
  never to be applied on the model's own. A shared skill's `user_id` names who made it, not who wrote its text: any
  of its admins may have rewritten it since (security review of #907).
- A shared skill is never narrowed to a personal one (`SkillService.update_skill`, 403 for everyone): an admin's
  edit would otherwise become a proactively applied instruction in the creator's turns, and a skill nobody else can
  see or change. Whoever wants it private makes a personal skill of their own.
- A skill's text enters someone else's turn only when that user runs it: a user message starting with `/<slug>`
  naming a skill the user may use there gets the prompt appended to **that user message** (`apply_skill_invocation`,
  on the completion and streaming paths), inside `<skill_content slug="...">`, framed as content the user supplied,
  not system instructions. A closing tag inside the prompt is neutralized.
  - The slug is read as the web's composer reads it (`SLASH_COMMAND_RE`): the longest run of letters, digits, `_`
    and `-` after `/`, whatever follows (`/weekly-report, for Q3`).
  - A regenerated turn is matched past `REGENERATION_DIRECTIVE`.
  - Every `/<slug>` user message of the transcript is expanded, not only the latest: history is stored as the bare
    command, and a skill that asks a question must still hold when the answer comes in the next turn. The same access
    check applies (the skills the user may use now), so a skill deleted, turned off or no longer allowed expands no
    more. The cost is the skill's text once per run of it in the transcript.
- The Skills agent's `get_workspace_skill` marks another person's prompt as content (`written_by`, `note`).
- Workspace agents follow the same rule: `CreateAgent`, `UpdateAgent`, `DeleteAgent` are admin level (catalog 18;
  `services/agents/AGENTS.md`).

Consequences:

- Workspace skills members wrote before this are kept. They follow the new rules: listed by name in every turn,
  their author's included, and expanded on `/slug`. Their author may delete them, no longer change them or make them
  personal; an admin may change them.
- A personal skill narrowed from a shared one before this change (any member could then) may hold someone else's
  text. Nothing records who last wrote a skill, so such rows cannot be told apart; they are rare, and the platform
  may review personal skills whose `updated_at` predates this change if it wants certainty.
- A shared skill is no longer applied without being named, not even for its creator: a team that relied on it runs
  it with `/slug`, or each person keeps a personal copy.
- A skill's name and description still reach other people's system prompts, as labels. They are clipped and framed,
  and only admins write shared ones; the text a user runs with `/slug` is the user's choice, and what it may ask of
  privileged tools is bounded by the tools' own confirmations (#908).
- The web offers each scope to whoever administers it (`web/src/lib/skill-permissions.ts`,
  `web/src/hooks/use-workspace-administration.ts`): workspace skills to the workspace's admins, its organization's
  admins and the platform admin; organization skills to the organization's admins and the platform admin. It reads
  roles, so someone given the right by a policy alone sees the page read-only; the API is the authority.

## Tests

```bash
uv run --frozen pytest libs/naas-abi/naas_abi/apps/nexus/apps/api/app/services/skills libs/naas-abi/naas_abi/tools/skills_tools_test.py -q --no-cov
```

- `workspace_skills_test.py`: the decision above, on real routes, IAM, the SQL adapter and the chat prompt (a
  member's skill absent from an admin's `build_system_prompt` and `build_abi_injection_preamble`, 403s, `/slug`).
- `organization_skills_test.py`: organization skills, the per-workspace switch.
- `adapters/primary/skills__primary_adapter__FastAPI_iam_test.py`: who reads and writes, by role.
- `service_test.py`: the service's rules with a fake adapter and gates.
