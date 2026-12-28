# GitHub link - AGENTS.md

## Purpose

A workspace linked to a GitHub repository and a folder of it (its module path there), and
Publish: the workspace's module goes there as a review branch and a draft pull request (#2210,
epic #2201). There is no mirror and no submodule: ADR
`docs/adr/20261222_nexus_slides_deck_contract.md`, D8.

## Files

| File | Role |
|---|---|
| `port.py` | `GitHubLink`, `GitHubLinkStorePort`, the errors, `parse_repo` / `parse_folder`, `review_branch`, `MODULE_DIRS`, `TOKEN_SECRET` |
| `service.py` | `GitHubLinkService`: `read`, `link` (the token must see the repository), `unlink`, `publish` |
| `adapters/secondary/database.py` | `GitHubLinkStoreDatabase`: `workspaces.github_repo` / `github_folder` (migration 0090), the token as the workspace secret `GITHUB_PUBLISH_TOKEN` (secrets service) |
| `adapters/primary/github_link__primary_adapter__FastAPI.py` | `GET/PUT/DELETE /api/github-link`, `POST /api/github-link/publish` (`?workspace_id=`) |

The publisher is the shared one, `git_projects/adapters/secondary/github.py`
(`GitHubRepoPublisher`, also the Apps builder's submit), built per workspace with its
repository and token, the base branch read from the repository (its default branch).

## Rules

- **The token is a secret.** Kept by the secrets service (encrypted, listed masked in
  Settings › Secrets like any other), read back only by `GitHubLinkStorePort.token` for the
  publisher. No response carries it (`GET` answers `token_set`), no log or audit detail names
  it, the publisher's `repr` leaves it out. A save without a token keeps the saved one.
- **Who:** `GET` is `ReadCode` (Publish shows from it); `PUT` and `DELETE` are
  `SetDefaultRepo`, the code section's admin setting (owners and admins), recorded as a
  configuration change (`settings.code.link_github` / `unlink_github`); `POST /publish` is
  `WriteCode`. No IAM action was added.
- **What is published:** the files under `MODULE_DIRS` (`slides/`, `assets/slides/`: decks,
  their theme and layouts) on the default branch of the workspace's Code repository
  (`ProjectFilesPort.read_published`), into the linked folder. Those directories are pruned
  there (a deck gone from the workspace goes from the branch); anything else in the folder is
  the project's and stays. Nothing goes outside the folder.
- **One review branch per workspace,** `nexus/<workspace slug>`: made from the repository's
  default branch, moved forward at each publish; the open pull request is found again, never
  opened twice. An unchanged module answers the branch and pull request as they are, with no
  commit.
- **Without a link** the route answers 409 and the web hides Publish; a module with nothing on
  the default branch answers 409 too.

## Tests

```bash
uv run pytest libs/naas-abi/naas_abi/apps/nexus/apps/api/app/services/github_link \
  libs/naas-abi/naas_abi/apps/nexus/apps/api/app/services/git_projects -q --no-cov \
  -o asyncio_mode=auto -c /dev/null --rootdir libs/naas-abi/naas_abi/apps/nexus/apps/api
```

The route test runs on a real IAM, the workspace's Code repository in git on disk and the
GitHub test double (`git_projects/testing.py`, `FakeGitHub`; never the real API): Publish
opens one draft pull request holding the module, publishing again moves the same branch and
keeps the pull request, only owners and admins link, and the token is in no response and no
captured log. Web: `lib/github-link.test.ts`, `code/r/[owner]/[repo]/publish-to-github.test.ts`.
