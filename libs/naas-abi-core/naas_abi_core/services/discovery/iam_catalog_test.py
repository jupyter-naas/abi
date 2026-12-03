"""The discovery catalog's actions and the subjects they reach."""

from naas_abi_core.services.discovery.iam_catalog import CATALOG


def _subjects(name: str) -> tuple[str, ...]:
    return next(a for a in CATALOG.actions if a.name == name).subjects


def test_opening_an_app_reaches_its_requests_and_its_websockets():
    assert _subjects("OpenApp") == ("abi.mod.*.*.*.app.*.http", "abi.mod.*.*.*.app.*.ws")


def test_listing_apps_reaches_no_app_subject():
    assert _subjects("ListApps") == ()
