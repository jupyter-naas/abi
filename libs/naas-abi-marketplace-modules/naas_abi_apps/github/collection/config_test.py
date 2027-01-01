"""The collection's configuration: lists, schedule, and how it loads."""

from __future__ import annotations

import pytest
from naas_abi_apps.common.runtime import configuration_from
from naas_abi_apps.github import GitHubConfiguration
from naas_abi_apps.github.collection.config import (
    GitHubCollectionConfiguration,
    collection_configuration,
)
from pydantic import ValidationError


def test_by_default_nothing_is_collected_nor_scheduled():
    collection = GitHubConfiguration().collection
    assert collection.repositories == [] and collection.projects == []
    assert collection.cron == "0 5 * * *"
    assert not collection.configured and not collection.scheduled


def test_listing_a_repository_schedules_the_job_unless_disabled():
    assert GitHubCollectionConfiguration(repositories=["o/app"]).scheduled
    assert not GitHubCollectionConfiguration(
        repositories=["o/app"], enabled=False
    ).scheduled


def test_a_mapping_loads_repositories_and_project_boards():
    collection = collection_configuration(
        {
            "repositories": [" jupyter-naas/abi "],
            "projects": [{"owner": "jupyter-naas", "number": 10}],
            "cron": "30 6 * * 1-5",
        }
    )
    assert collection.repositories == ["jupyter-naas/abi"]
    assert [p.scope for p in collection.projects] == ["jupyter-naas#10"]
    assert collection.cron == "30 6 * * 1-5"


def test_the_environment_variable_takes_json():
    configuration = configuration_from(
        GitHubConfiguration,
        "GITHUB",
        {"GITHUB_COLLECTION": '{"repositories": ["o/app"], "cron": "@daily"}'},
    )
    assert configuration.collection.repositories == ["o/app"]
    assert configuration.collection.cron == "@daily"


@pytest.mark.parametrize(
    "value",
    [
        {"repositories": ["not-a-repository"]},
        {"repositories": ["o/../x"]},
        {"repositories": ["o/app", "O/App"]},
        {"projects": [{"owner": "o", "number": 0}]},
        {"projects": [{"owner": "o", "number": 1}, {"owner": "O", "number": 1}]},
        {"cron": "every day"},
    ],
)
def test_a_bad_entry_fails_at_load(value):
    with pytest.raises((ValidationError, ValueError)):
        collection_configuration(value)
