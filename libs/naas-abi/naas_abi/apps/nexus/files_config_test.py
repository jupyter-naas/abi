"""``files.archive`` and ``files.stats``: the limits of a folder archive and of a
folder's size, in the YAML or the environment."""

from __future__ import annotations

import pytest
from naas_abi import NexusConfig, nexus_settings_kwargs
from naas_abi.apps.nexus.apps.api.app.core.config import Settings
from naas_abi.apps.nexus.files_config import (
    FilesArchiveBackgroundConfig,
    FilesArchiveConfig,
    FilesStatsConfig,
)


@pytest.fixture
def clean_env(monkeypatch: pytest.MonkeyPatch, tmp_path):
    monkeypatch.delenv("FILES", raising=False)
    monkeypatch.chdir(tmp_path)  # Settings reads .env there


def test_the_defaults_are_2000_files_500_mb_one_per_user_four_in_all(clean_env) -> None:
    archive = Settings().files.archive

    assert archive == FilesArchiveConfig(
        max_files=2_000, max_bytes=500 * 1024 * 1024, max_concurrent=4, max_per_user=1
    )


def test_the_yaml_sets_them(clean_env) -> None:
    config = NexusConfig(files={"archive": {"max_files": 5_000, "max_concurrent": 8}})

    archive = Settings(**nexus_settings_kwargs(config)).files.archive

    assert (archive.max_files, archive.max_bytes, archive.max_concurrent) == (
        5_000,
        500 * 1024 * 1024,
        8,
    )


def test_the_environment_sets_them_when_the_yaml_does_not(
    clean_env, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FILES", '{"archive": {"max_bytes": 1073741824}}')

    archive = Settings(**nexus_settings_kwargs(NexusConfig())).files.archive

    assert (archive.max_files, archive.max_bytes) == (2_000, 1024**3)


def test_a_limit_is_positive() -> None:
    with pytest.raises(ValueError):
        FilesArchiveConfig(max_files=0)


def test_a_prepared_archive_defaults_to_50000_files_20_gib_two_per_user_two_in_all_24_h(
    clean_env,
) -> None:
    background = Settings().files.archive.background

    assert background == FilesArchiveBackgroundConfig(
        max_files=50_000,
        max_bytes=20 * 1024**3,
        max_per_user=2,
        max_concurrent=2,
        retention_hours=24,
    )


def test_the_yaml_and_the_environment_set_the_prepared_archive(
    clean_env, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = NexusConfig(files={"archive": {"background": {"max_files": 80_000}}})
    assert (
        Settings(**nexus_settings_kwargs(config)).files.archive.background.max_files
        == 80_000
    )

    monkeypatch.setenv("FILES", '{"archive": {"background": {"retention_hours": 2}}}')
    background = Settings(
        **nexus_settings_kwargs(NexusConfig())
    ).files.archive.background
    assert (background.retention_hours, background.max_concurrent) == (2, 2)


def test_a_prepared_archive_limit_is_positive_and_unknown_keys_are_refused() -> None:
    with pytest.raises(ValueError):
        FilesArchiveBackgroundConfig(retention_hours=0)
    with pytest.raises(ValueError):
        FilesArchiveBackgroundConfig(max_jobs=3)


def test_folder_stats_default_to_10000_objects_300_s_four_at_a_time(clean_env) -> None:
    stats = Settings().files.stats

    assert stats == FilesStatsConfig(
        max_objects=10_000, ttl_seconds=300, max_concurrent=4
    )


def test_the_yaml_and_the_environment_set_the_folder_stats(
    clean_env, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = NexusConfig(files={"stats": {"max_objects": 50_000}})
    assert Settings(**nexus_settings_kwargs(config)).files.stats.max_objects == 50_000

    monkeypatch.setenv("FILES", '{"stats": {"ttl_seconds": 60}}')
    stats = Settings(**nexus_settings_kwargs(NexusConfig())).files.stats
    assert (stats.ttl_seconds, stats.max_concurrent) == (60, 4)


def test_a_folder_stats_limit_is_positive_and_unknown_keys_are_refused() -> None:
    for field in ("max_objects", "ttl_seconds", "max_concurrent"):
        with pytest.raises(ValueError):
            FilesStatsConfig(**{field: 0})
    with pytest.raises(ValueError):
        FilesStatsConfig(max_bytes=3)
