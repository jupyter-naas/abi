"""Generic tests every AgentProfiles adapter must pass. Subclass and provide a `profiles` fixture: the adapter of a
workspace whose profiles, as the caller reads them, are `USABLE` (its model offered) and `NOT_OFFERED` (usable, its
model not offered), and nothing else the caller may read."""

from naas_abi_core.services.work.workflows.domain.models import ProfileChoice

USABLE = "usable"
NOT_OFFERED = "not-offered"


class AgentProfilesContract:
    async def test_every_profile_the_caller_may_read(self, profiles):
        found = await profiles.profiles()

        assert {choice.id for choice in found} == {USABLE, NOT_OFFERED}
        assert all(isinstance(choice, ProfileChoice) for choice in found)

    async def test_a_profile_with_its_model_and_the_offer_of_it(self, profiles):
        usable = await profiles.profile(USABLE)
        not_offered = await profiles.profile(NOT_OFFERED)

        assert usable is not None and usable.usable and usable.model_offered
        assert usable.model and usable.name
        assert not_offered is not None and not not_offered.model_offered

    async def test_a_profile_that_is_not_there_is_none(self, profiles):
        assert await profiles.profile("gone") is None
