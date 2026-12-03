"""What coordinators' secrets are made of: the scope a coordinator uses, a secret as it is listed, and the strings a
write may not hold."""

from dataclasses import dataclass

ORGANISATION_NO_SECRETS = "The organisation coordinator uses no secrets: ask the project's or workspace's coordinator, or the owner."


@dataclass(frozen=True)
class SecretsScope:
    """Whose secrets a coordinator uses: a project's, exactly what its task agents get (its own, its workspace's and its
    organisation's), or a workspace's alone (`project_id` None: its own and its organisation's), the narrowest winning by
    name. `label` names it in messages and listings: "acme/web", "acme"."""

    workspace_id: str
    project_id: int | None
    label: str


@dataclass(frozen=True)
class ScopeSecret:
    """A secret a coordinator may use, as it is listed: never its value. `level` is organisation, workspace or project,
    and `scope_id` the workspace's or project's id (None for the organisation's)."""

    name: str
    level: str
    scope_id: int | str | None
    description: str = ""


@dataclass(frozen=True)
class SecretMasks:
    """A secret's name and the strings that count as its value: what a coordinator's writes may not hold."""

    name: str
    masks: tuple[str, ...]
