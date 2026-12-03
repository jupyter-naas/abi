from naas_abi_core.services.work.actor import Actor, actor_json, actor_of


def test_an_actor_s_json_holds_their_principal_id_and_name():
    assert actor_json(Actor("user:3", "Ada")) == {"id": "user:3", "name": "Ada"}
    assert actor_json(None) is None


def test_documents_written_by_no_one_hold_no_actor():
    assert actor_of(None, None) is None
    assert actor_of(None, "Ada") is None
    assert actor_of("user:3", "Ada") == Actor("user:3", "Ada")
    assert actor_of("user:3", None) == Actor("user:3", "")
