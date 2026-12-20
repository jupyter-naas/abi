"""The routes a Master calls (`api_routes.ROUTES`) are the web app's own, at the same method and path: a route the
Master's brief names cannot be one the web app does not serve. A PATCH body that names a field its route does not
change is refused, naming the route that changes it."""

from __future__ import annotations

import pytest
from fastapi.routing import APIRoute
from naas_abi.apps.nexus.apps.api.app.services.work.adapters.primary.work__primary_adapter__models import (
    ProjectChangesRequest,
    ScheduleChangesRequest,
    TaskChangesRequest,
)
from naas_abi.apps.nexus.apps.api.app.services.work.handlers import router
from naas_abi_core.services.work.api_routes import ROUTES
from pydantic import ValidationError

PREFIX = "/api/work"


def test_each_route_of_the_master_that_the_web_app_names_is_one_of_its_api():
    served = {
        (method, PREFIX + route.path)
        for route in router.routes
        if isinstance(route, APIRoute)
        for method in route.methods
    }
    for route in ROUTES:
        if route.web:
            assert (route.method, route.path) in served, route


@pytest.mark.parametrize(
    "model, body, said",
    [
        (TaskChangesRequest, {"stage": "qa"}, "POST /api/work/tasks/{task_id}/move"),
        (TaskChangesRequest, {"archived": True}, "/archive"),
        (ProjectChangesRequest, {"owner": "x"}, "PATCH /api/work/projects/{project_id}"),
        (ScheduleChangesRequest, {"owner_id": "x"}, "PATCH /api/work/schedules/{schedule_id}"),
    ],
)
def test_a_patch_names_the_route_of_a_field_it_does_not_change(model, body, said):
    with pytest.raises(ValidationError) as refused:
        model.model_validate(body)
    assert said in str(refused.value)
    assert f"`{next(iter(body))}`" in str(refused.value)


def test_a_patch_of_known_fields_is_taken():
    assert TaskChangesRequest.model_validate({"title": "Fixed"}).title == "Fixed"
