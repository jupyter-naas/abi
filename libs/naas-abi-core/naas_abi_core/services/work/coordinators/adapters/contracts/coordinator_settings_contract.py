"""Generic tests every CoordinatorSettingsStore adapter must pass. Provide a `store` fixture, for organisation `o1`."""

import pytest

from naas_abi_core.services.work.coordinators.domain.models import (
    CoordinatorConfig,
    CoordinatorSettings,
    Recipe,
    SettingsChanged,
    organisation_key,
    project_key,
    workspace_key,
)

WEB = project_key(3, "ann")
ACME = workspace_key("w1", "ann")
ORG = organisation_key("o1", "ann")


class CoordinatorSettingsContract:
    async def test_the_defaults_come_before_anything_is_chosen(self, store):
        assert await store.settings() == CoordinatorSettings(
            Recipe("claude"), Recipe("claude"), 10, 15, Recipe("claude"), 6, 10
        )
        assert await store.config(WEB) == CoordinatorConfig(
            WEB, enabled=False, recipe=None
        )
        assert await store.config(ORG) == CoordinatorConfig(
            ORG, enabled=False, recipe=None
        )
        assert await store.configs() == []

    async def test_settings_are_kept_whole(self, store):
        settings = CoordinatorSettings(
            Recipe("codex", "gpt-5", "high"),
            Recipe("claude", None, "low"),
            5,
            30,
            Recipe("claude", "opus", "max"),
            9,
            0,
        )

        await store.save_settings(settings)
        await store.save_settings(settings)

        assert await store.settings() == settings

    async def test_a_coordinator_s_settings_are_kept_whole(self, store):
        workspace = CoordinatorConfig(ACME, True, Recipe("claude", "opus", "high"))
        project = CoordinatorConfig(WEB, True)

        await store.save_config(workspace)
        await store.save_config(project)

        assert await store.config(ACME) == workspace
        assert await store.config(WEB) == project
        assert await store.configs() == [
            workspace,
            project,
        ]  # by key: workspaces, then projects

    async def test_the_organisation_coordinator_s_settings_are_kept_whole_before_the_others(
        self, store
    ):
        organisation = CoordinatorConfig(ORG, True, Recipe("claude", "opus"))
        project = CoordinatorConfig(WEB, True)

        await store.save_config(project)
        await store.save_config(organisation)

        assert await store.config(ORG) == organisation
        assert await store.configs() == [
            organisation,
            project,
        ]  # by key: the organisation, workspaces, projects

    async def test_a_coordinator_s_settings_are_replaced(self, store):
        await store.save_config(CoordinatorConfig(ACME, True, Recipe("codex")))
        off = CoordinatorConfig(ACME, False, None)

        await store.save_config(off)

        assert await store.config(ACME) == off
        assert await store.configs() == [off]

    async def test_a_project_and_a_workspace_of_the_same_id_are_two(self, store):
        await store.save_config(CoordinatorConfig(workspace_key("3", "ann"), True))

        assert (await store.config(WEB)).enabled is False
        assert (await store.config(workspace_key("3", "ann"))).enabled is True

    async def test_a_save_on_a_version_is_refused_once_another_save_came_first(
        self, store
    ):
        await store.save_settings(CoordinatorSettings(quiet_minutes=5), if_version=0)
        read = await store.settings()

        await store.save_settings(
            CoordinatorSettings(quiet_minutes=7), if_version=read.version
        )
        with pytest.raises(SettingsChanged):
            await store.save_settings(
                CoordinatorSettings(quiet_minutes=9), if_version=read.version
            )
        with pytest.raises(SettingsChanged):
            await store.save_settings(
                CoordinatorSettings(quiet_minutes=9), if_version=0
            )

        assert (await store.settings()).quiet_minutes == 7

    async def test_a_coordinator_s_save_on_a_version_is_refused_once_another_save_came_first(
        self, store
    ):
        await store.save_config(CoordinatorConfig(WEB, True), if_version=0)
        read = await store.config(WEB)
        assert read.version > 0

        await store.save_config(CoordinatorConfig(WEB, False), if_version=read.version)
        with pytest.raises(SettingsChanged):
            await store.save_config(
                CoordinatorConfig(WEB, True), if_version=read.version
            )

        assert (await store.config(WEB)).enabled is False
