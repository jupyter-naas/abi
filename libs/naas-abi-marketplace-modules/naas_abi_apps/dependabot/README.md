# Dependabot

Reviews the pull requests Dependabot opens, so that they neither wait for weeks nor
merge on a green CI alone. Three parts, on one set of rules:

- **Scheduled review** (`workflow.review_dependabot_pull_requests_workflow`, working
  days at 05:10 UTC): one verdict per open pull request, archived as JSON under
  `dependabot/<owner>/<repo>/`, and written on GitHub when `DEPENDABOT_ACTIONS` allows it.
- **Regression test** (`scripts/regression.py`, on a machine with a checkout): merges the
  pull request into today's base branch in a throwaway worktree and runs the checks of
  `scripts/regression.yaml` on both sides.
- **Agent** `Dependabot`: answers on both, and writes nothing.

## Verdicts

| Verdict | When | With `DEPENDABOT_ACTIONS` |
|---|---|---|
| `MERGE` | minor and patch bumps, no conflict, every check passed | `comment` |
| `REVIEW` | a major bump, or an action pinned by commit, without a note; a `check` note | `comment` |
| `FIX` | a check failed | `comment` |
| `REBASE` | conflicts | `rebase`: asks Dependabot |
| `WAIT` | checks running | nothing: the next run decides |
| `HOLD` | a `hold` note: the code must be migrated with the bump | `comment` |
| `CLOSE` | a `close` note on the only package bumped | `close`: says why, then closes |

It writes once per commit and verdict, and never merges. Only a rebase is asked again,
when the conflict is still there on a later day: three times at most.

## What reviews learn

`workflows/utils/packages.yaml` holds one note per package a review looked into. Add one
when a bump needs more than its CI, or brings nothing: the next pull request on that
package gets its verdict from it.

## Settings

| Variable | Default | |
|---|---|---|
| `DEPENDABOT_REPOSITORIES` | none | `owner/repo`, comma-separated |
| `DEPENDABOT_ACTIONS` | none | `comment`, `rebase`, `close` |
| `DEPENDABOT_IGNORED_PULL_REQUESTS` | none | `owner/repo#12`, comma-separated |
| `DEPENDABOT_CHAT_MODEL` | the engine's | the agent's model |

The token is the engine secret `applications.dependabot/GITHUB_ACCESS_TOKEN`: pull
requests and checks in read, and pull requests in write when actions are allowed.

## Test a pull request

```bash
uv run --project libs/naas-abi-marketplace-modules --extra dependabot \
  python -m naas_abi_apps.dependabot.scripts.regression --pull 2305
```
