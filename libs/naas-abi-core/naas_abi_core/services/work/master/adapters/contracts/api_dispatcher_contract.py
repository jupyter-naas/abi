"""Generic tests every ApiDispatcher adapter must pass.

Provide a `dispatcher` fixture serving, as the work API would:
- `GET /api/work/tasks/{id}`: 200 with `{"id": <id as a number>, "title": "Fix login"}` for 44, 404 with `{"detail": ...}`
  else;
- `POST /api/work/tasks/{id}/move`: 200 with `{"id": <id>, "moved_to": <body's stage>}`;
- `DELETE /api/work/tasks/{id}`: 204 with no body;
- `GET /api/work/text`: 200 with the text `plain`;
- `GET /api/work/me`: 200 with `{"user": <the principal id of the actor the call acts as>}`, or `{"user": None}` for the
  Master's own reads.
and a `moves` fixture: the stages the move route was asked for, in order."""

from naas_abi_core.services.work.actor import Actor

ADA = Actor("user:ada", "Ada")


class ApiDispatcherContract:
    async def test_a_get_gives_the_status_and_the_json(self, dispatcher):
        reply = await dispatcher.call("GET", "/api/work/tasks/44")

        assert (reply.status, reply.body) == (200, {"id": 44, "title": "Fix login"})

    async def test_a_body_reaches_the_route_and_its_work_happens(
        self, dispatcher, moves
    ):
        reply = await dispatcher.call(
            "POST", "/api/work/tasks/44/move", {"stage": "ready"}
        )

        assert (reply.status, reply.body) == (200, {"id": 44, "moved_to": "ready"})
        assert moves == ["ready"]

    async def test_a_refusal_keeps_its_status_and_detail(self, dispatcher):
        reply = await dispatcher.call("GET", "/api/work/tasks/9")

        assert reply.status == 404 and "detail" in reply.body

    async def test_an_empty_reply_has_no_body(self, dispatcher):
        reply = await dispatcher.call("DELETE", "/api/work/tasks/44")

        assert (reply.status, reply.body) == (204, None)

    async def test_text_comes_back_as_text(self, dispatcher):
        reply = await dispatcher.call("GET", "/api/work/text")

        assert (reply.status, reply.body) == (200, "plain")

    async def test_a_call_acts_as_the_admin_who_approved_it_or_as_the_master(
        self, dispatcher
    ):
        assert (
            await dispatcher.call(
                "POST", "/api/work/tasks/44/move", {"stage": "ready"}, as_actor=ADA
            )
        ).status == 200
        assert (await dispatcher.call("GET", "/api/work/me", as_actor=ADA)).body == {
            "user": ADA.id
        }
        assert (await dispatcher.call("GET", "/api/work/me")).body == {"user": None}

    async def test_an_unknown_route_is_not_found(self, dispatcher):
        assert (await dispatcher.call("GET", "/api/work/nowhere")).status == 404
