"""The rule of a repository id a sandbox clones: the same cases as the work service's
(`work/projects/domain/repository_id_test.py`), so each repository a project names can be cloned."""

import pytest
from naas_abi_core.services.coding_environment.CodingEnvironmentPorts import (
    repository_ok,
)

REPOSITORIES = [
    ("acme/app", True),
    ("github:acme/app", True),
    ("gitlab:group/sub/app", True),
    ("gitlab:" + "/".join(["g"] * 20) + "/app", True),  # 20 owner segments
    ("gitlab:" + "/".join(["g"] * 21) + "/app", False),
    ("acme/my_app.v2-x", True),
    ("a" * 100 + "/app", True),
    ("a" * 101 + "/app", False),  # a segment longer than 100 characters
    ("acme/.github", False),  # a segment that starts with `.`
    ("acme/-app", False),  # or with `-`
    ("acme/..", False),
    ("group/sub/app", False),  # subgroups only on a named forge
    ("acme", False),
    ("acme/", False),
    ("/app", False),
    ("acme//app", False),
    ("acme/app name", False),
    ("acme/ăpp", False),  # ASCII only
    ("GitHub:acme/app", False),  # a forge name is lowercase
    ("1forge:acme/app", False),
    (":acme/app", False),
    ("a:b:acme/app", False),
    ("x" * 33 + ":acme/app", False),
    ("", False),
]


@pytest.mark.parametrize(
    ("repository", "ok"), REPOSITORIES, ids=lambda case: repr(case)[:40]
)
def test_repository_ok(repository, ok):
    assert repository_ok(repository) is ok
