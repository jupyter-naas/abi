"""Generic tests every OwnerAccess adapter must pass. Subclass and provide a `world` fixture: the adapter, then
`share(principal_id) -> project_id` (a project shared with that principal) and `unshare(principal_id, project_id)`."""


class OwnerAccessContract:
    async def test_an_owner_works_on_a_project_shared_with_them_until_it_is_unshared(
        self, world
    ):
        owners, share, unshare = world
        project = await share("user:2")

        assert await owners.works_on("user:2", project)
        assert not await owners.works_on("user:3", project)
        await unshare("user:2", project)
        assert not await owners.works_on("user:2", project)

    async def test_no_one_works_on_a_project_that_doesn_t_exist(self, world):
        owners, share, _ = world
        await share("user:2")

        assert not await owners.works_on("user:2", 404)
