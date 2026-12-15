"""Generic tests every NeedsYouStore adapter must pass. Provide a `store` fixture (organisation `o1`)."""

from naas_abi_core.services.work.needs_you.domain.models import Item


def item(ref: str = "request:7", key: str = "work/o1/request/7", **values) -> Item:
    return Item(
        ref,
        key,
        values.pop("recipients", ("usr_ann", "usr_bob")),
        values.pop("title", "Request 7 on task 44 waits for an answer"),
        values.pop("body", "web: a coordinator asks to land it."),
        values.pop("link", "/workspace/w1/work/tasks/44"),
        **values,
    )


class NeedsYouStoreContract:
    async def test_there_are_none_at_first(self, store):
        assert await store.all() == []

    async def test_an_item_is_kept_whole_and_saved_again_over_itself(self, store):
        kept = item(container=".../work:project/3")
        await store.save(kept)
        sent = Item(**{**kept.__dict__, "notified": True})
        await store.save(sent)

        assert await store.all() == [sent]

    async def test_a_wait_s_ref_of_any_text_is_kept(self, store):
        ref = "wait:agent:ses 9/é@2026-12-15T10:11:12.123456+00:00:usr_ann"
        await store.save(item(ref, "work/o1/wait/1", recipients=("usr_ann",)))

        [kept] = await store.all()
        assert kept.ref == ref and kept.recipients == ("usr_ann",)

    async def test_a_removed_item_is_gone_and_gone_is_fine(self, store):
        await store.save(item("request:7"))
        await store.save(item("request:8", "work/o1/request/8"))

        await store.remove("request:7")
        await store.remove("request:7")

        assert [i.ref for i in await store.all()] == ["request:8"]

    async def test_numbers_are_never_given_twice(self, store):
        first = await store.next_number()
        second = await store.next_number()

        assert second > first >= 1
