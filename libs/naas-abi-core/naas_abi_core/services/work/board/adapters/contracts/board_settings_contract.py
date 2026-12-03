"""Generic tests every BoardSettings adapter must pass. Subclass and provide a `settings` fixture: one workspace's."""

import dataclasses

import pytest

from naas_abi_core.services.work.board.domain.models import (
    SettingsChanged,
    WorkflowSettings,
)


class BoardSettingsContract:
    async def test_settings_are_the_defaults_until_saved(self, settings):
        assert await settings.load() == WorkflowSettings()

    async def test_saving_again_replaces_them(self, settings):
        await settings.save(WorkflowSettings(archive_after_days=30))
        await settings.save(WorkflowSettings(archive_after_days=14))

        assert await settings.load() == WorkflowSettings(archive_after_days=14)

    async def test_off_is_kept_apart_from_the_default(self, settings):
        await settings.save(WorkflowSettings(archive_after_days=None))

        assert (await settings.load()).archive_after_days is None

    async def test_usage_threshold_survives_save_and_archive_changes(self, settings):
        from dataclasses import replace

        await settings.save(WorkflowSettings(usage_threshold=95))
        assert (await settings.load()).usage_threshold == 95
        await settings.save(replace(await settings.load(), archive_after_days=14))
        assert (await settings.load()).usage_threshold == 95

    async def test_the_send_back_limit_is_5_until_saved(self, settings):
        assert (await settings.load()).send_back_limit == 5

    async def test_the_send_back_limit_survives_saves_of_the_other_settings_and_the_other_way_round(
        self, settings
    ):
        from dataclasses import replace

        await settings.save(WorkflowSettings(send_back_limit=2))
        await settings.save(
            replace(await settings.load(), archive_after_days=None, usage_threshold=80)
        )
        assert await settings.load() == WorkflowSettings(
            archive_after_days=None, usage_threshold=80, send_back_limit=2
        )
        await settings.save(replace(await settings.load(), send_back_limit=20))
        assert await settings.load() == WorkflowSettings(
            archive_after_days=None, usage_threshold=80, send_back_limit=20
        )

    async def test_a_save_returns_the_settings_with_their_version(self, settings):
        saved = await settings.save(WorkflowSettings(archive_after_days=30))

        assert saved == WorkflowSettings(archive_after_days=30) and saved.version > 0
        assert (await settings.load()).version == saved.version

    async def test_a_save_of_settings_changed_since_they_were_read_is_refused(
        self, settings
    ):
        read = await settings.save(WorkflowSettings(archive_after_days=30))
        await settings.save(dataclasses.replace(read, usage_threshold=80))

        with pytest.raises(SettingsChanged):
            await settings.save(dataclasses.replace(read, archive_after_days=14))

        assert await settings.load() == WorkflowSettings(
            archive_after_days=30, usage_threshold=80
        )

    async def test_a_workspace_without_settings_reads_the_platform_s_defaults(
        self, settings
    ):
        await settings.save_defaults(
            WorkflowSettings(archive_after_days=14, usage_threshold=70)
        )

        assert await settings.load() == WorkflowSettings(
            archive_after_days=14, usage_threshold=70
        )
        await settings.save(WorkflowSettings(archive_after_days=None))
        assert await settings.load() == WorkflowSettings(archive_after_days=None)
