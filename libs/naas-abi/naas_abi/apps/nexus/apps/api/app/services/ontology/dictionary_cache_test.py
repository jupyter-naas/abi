import asyncio
import os

from naas_abi.apps.nexus.apps.api.app.services.ontology.dictionary_cache import (
    DictionaryCache,
    fingerprint,
)


def run(coro):
    return asyncio.run(coro)


def test_builds_once_while_the_files_stay_the_same(tmp_path):
    path = tmp_path / "a.ttl"
    path.write_text("one")
    cache = DictionaryCache()
    builds = []

    async def build():
        builds.append(1)
        return {"items": [len(builds)]}

    assert run(cache.get(["ref"], [str(path)], build)) == {"items": [1]}
    assert run(cache.get(["ref"], [str(path)], build)) == {"items": [1]}
    assert len(builds) == 1
    # Another scope (other refs) is another dictionary.
    assert run(cache.get(["other"], [str(path)], build)) == {"items": [2]}


def test_an_edited_file_or_a_fresh_ask_builds_again(tmp_path):
    path = tmp_path / "a.ttl"
    path.write_text("one")
    cache = DictionaryCache()
    count = {"n": 0}

    async def build():
        count["n"] += 1
        return {"n": count["n"]}

    run(cache.get(["ref"], [str(path)], build))
    path.write_text("one and two")
    os.utime(path, ns=(1, 1))
    assert run(cache.get(["ref"], [str(path)], build)) == {"n": 2}
    assert run(cache.get(["ref"], [str(path)], build, fresh=True)) == {"n": 3}
    cache.clear()
    assert run(cache.get(["ref"], [str(path)], build)) == {"n": 4}


def test_an_entry_expires_and_the_oldest_scope_goes_first(tmp_path):
    now = {"t": 0.0}
    cache = DictionaryCache(ttl=10, entries=2, clock=lambda: now["t"])
    count = {"n": 0}

    async def build():
        count["n"] += 1
        return {"n": count["n"]}

    run(cache.get(["a"], [], build))
    now["t"] = 11
    assert run(cache.get(["a"], [], build)) == {"n": 2}
    run(cache.get(["b"], [], build))
    run(cache.get(["c"], [], build))
    assert run(cache.get(["a"], [], build)) == {"n": 5}


def test_a_path_that_is_no_file_is_still_part_of_the_print():
    assert fingerprint(["urn:created", "urn:created"]) == (("urn:created", -1, -1),)
