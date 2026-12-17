# naas-abi-stack

The **ABI product version** (3.x today) is not the same as the semver of individual
PyPI packages (`naas-abi`, `naas-abi-core`, …). External communication uses ABI
3.0, ABI 3.1, and so on; this package records which exact package versions were
validated together for each product release.

Install a product version in one step:

```bash
uv pip install "naas-abi-stack==3.1.0"
```

That pulls the pinned set declared in this package’s `dependencies` (exact `==`
versions only).

## How versions move

- **ABI 3.0** (2026-10-20): the first NATS generation; see the compatibility table
  in the repository root `README.md`.
- **ABI 3.1+**: bumped by the [release train](../../.github/workflows/release-train.yml)
  after package versions on `main` are regenerated, tests pass, and a human
  approves publication through the protected GitHub environment.
- **ABI 4.0** (hypothetical): only when explicitly chosen in the release-train
  workflow (product decision), not from automatic package semver majors.

Individual packages continue to use python-semantic-release on `main`; their
versions can advance faster than the product number. Use `naas-abi-stack` when
you need a known-good combination.

## Regenerating pins locally

```bash
uv run python scripts/release_train.py regenerate-pins
```

See `scripts/release_train.py --help` for bump and notes generation.