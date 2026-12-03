"""Generic tests every MasterSettingsStore adapter must pass. Provide a `settings` fixture."""

from naas_abi_core.services.work.master.domain.models import MasterSettings


class MasterSettingsContract:
    async def test_nothing_is_chosen_at_first(self, settings):
        assert await settings.get() == MasterSettings(None, "claude")

    async def test_the_settings_are_kept_whole(self, settings):
        await settings.save(MasterSettings(4, "codex", "gpt-5.5", "high"))

        assert await settings.get() == MasterSettings(4, "codex", "gpt-5.5", "high")

    async def test_saving_replaces_them(self, settings):
        await settings.save(MasterSettings(4, "codex", "gpt-5.5", "high"))
        await settings.save(MasterSettings(None, "claude"))

        assert await settings.get() == MasterSettings(None, "claude")
