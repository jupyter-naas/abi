from pathlib import Path

from naas_abi.apps.nexus.slides.generate import main, render_generated, stale_files


def test_the_generated_files_are_up_to_date() -> None:
    assert stale_files() == [], (
        "The slides contract's generated files are stale: regenerate them with "
        "`python -m naas_abi.apps.nexus.slides.generate`"
    )


def test_check_fails_on_a_stale_file_and_writing_fixes_it(tmp_path: Path) -> None:
    for name, content in render_generated().items():
        (tmp_path / name).write_text(content, encoding="utf-8")
    (tmp_path / "structure_shapes.ttl").write_text(
        "# edited by hand\n", encoding="utf-8"
    )
    assert stale_files(tmp_path) == ["structure_shapes.ttl"]
    assert main(["--check"], tmp_path) == 1
    assert main([], tmp_path) == 0
    assert main(["--check"], tmp_path) == 0
