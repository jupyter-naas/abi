import pytest

from naas_abi_core.services.work.master.domain.models import InvalidRequest
from naas_abi_core.services.work.master.domain.routes import check_route

pytestmark = pytest.mark.anyio


def test_a_route_of_the_api_passes_as_it_is():
    assert check_route("post", "/api/work/tasks/44/move") == (
        "POST",
        "/api/work/tasks/44/move",
    )
    assert check_route("GET", "/api/work/board?x=1") == ("GET", "/api/work/board?x=1")


@pytest.mark.parametrize(
    "path",
    [
        "/api/work/master/requests/3/approve",
        "/api/work/master",
        "/api/work/MASTER/requests",
        "/api/work/%6Daster/requests/3/approve",
        "/api/work/tasks/../master/requests/3/approve",
        "/api/master/requests/3/approve",
        "/api/auth/login",
        "/api/auth/logout",
        "/api/auth",
        "/api/work/coordinators/requests/3/approve",
        "/api/work/coordinators/requests/3/decline",
        "/api/work/Coordinators/Requests/3/approve",
        "/api/work/coordinators/%72equests/3/approve",
        "/api/work/coordinators/project/3/../../requests/3/approve",
        "/api/coordinators/requests/3/approve",
        "/api/account/passkeys/3",
        "/api/users/invites",
        "/api/Users/2",
        "/api/work/tasks/../../users/2/passkey-link",
        "/api/iam/roles",
    ],
)
def test_the_master_can_never_reach_its_own_approvals_the_login_or_the_users(path):
    with pytest.raises(InvalidRequest, match="never"):
        check_route("POST", path)


@pytest.mark.parametrize(
    "path",
    [
        "/api//work/tasks",
        "/api/./tasks",
        "/api/work/tasks/..",
        "api/work/tasks",
        "/elsewhere",
        "/api/x\\y",
    ],
)
def test_a_path_must_be_a_plain_api_path(path):
    with pytest.raises(InvalidRequest):
        check_route("GET", path)


def test_a_live_stream_never_ends_so_it_is_refused():
    with pytest.raises(InvalidRequest, match="stream"):
        check_route("GET", "/api/work/board/stream")


def test_only_http_methods_the_api_uses():
    with pytest.raises(InvalidRequest, match="GET, POST"):
        check_route("TRACE", "/api/work/board")


@pytest.mark.parametrize(
    "path",
    [
        "/api/users#",
        "/api/work/master#x",
        "/api/work/master%23",
        "/api/work/tasks/44#notes",
        "/api/work/board?x=1#y",
    ],
)
def test_a_path_with_a_fragment_is_refused(path):
    """A client drops what follows `#`: `/api/users#` would call `/api/users`, which the Master never reaches."""
    with pytest.raises(InvalidRequest, match="holds a `#`"):
        check_route("GET", path)


@pytest.mark.parametrize(
    "path",
    ["/api/work/tasks/44/move%0A", "/api/work/tasks/44/move\n", "/api/work/tasks%00"]
    + [
        '/api/work/tasks/44/move?x=1\n\n{"stage": "qa"}',
        "/api/work/board?x=\u202e",
    ],
)
def test_a_path_with_a_control_character_is_refused(path):
    """`move%0A` was no move to the gate that asks the person, and a move to the route that ran it."""
    with pytest.raises(InvalidRequest, match="control character"):
        check_route("POST", path)
