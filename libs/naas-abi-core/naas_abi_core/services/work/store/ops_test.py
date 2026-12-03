import pytest

from naas_abi_core.services.work.store.ops import (
    STAGE_OPS_KEPT,
    is_real,
    kept_stage_ops,
    new_op_id,
    op_document_id,
    stage_op,
    stage_op_parts,
)


def test_each_op_gets_its_own_id_safe_in_document_ids():
    first, second = new_op_id(), new_op_id()

    assert first != second
    assert len(first) == 32 and first.isalnum()


def test_a_stage_op_entry_names_the_op_and_the_card_version_it_was_written_on():
    op = new_op_id()

    assert stage_op(op, 4) == f"{op}@4"
    assert stage_op_parts(f"{op}@4") == (op, 4)
    with pytest.raises(ValueError):
        stage_op("not an op", 4)
    with pytest.raises(ValueError):
        stage_op_parts(f"{op}@four")


def test_an_op_or_an_entry_with_a_final_newline_is_refused():
    op = new_op_id()

    for entry in (f"{op}@4\n", f"{op}\n@4"):
        with pytest.raises(ValueError):
            stage_op_parts(entry)
    with pytest.raises(ValueError):
        stage_op(f"{op}\n", 4)


def test_the_event_and_the_run_of_an_op_have_ids_a_repeat_finds():
    op = new_op_id()

    assert op_document_id(12, 4, op) == f"12:4:{op}"
    assert op_document_id(12, 4, op, "run") == f"12:4:{op}:run"


def test_stage_ops_keep_the_last_sixteen_and_say_which_leave():
    entries = tuple(stage_op(new_op_id(), version) for version in range(STAGE_OPS_KEPT))
    newest = stage_op(new_op_id(), STAGE_OPS_KEPT)

    kept, leaving = kept_stage_ops(entries, newest)

    assert kept == (*entries[1:], newest)
    assert leaving == entries[:1]
    assert kept_stage_ops(kept, newest) == (kept, ())


def test_an_event_is_real_when_marked_or_named_by_its_card():
    entry = stage_op(new_op_id(), 3)

    assert is_real(entry, (entry,), marked_real=False)
    assert is_real(entry, (), marked_real=True)
    assert not is_real(entry, (), marked_real=False)
