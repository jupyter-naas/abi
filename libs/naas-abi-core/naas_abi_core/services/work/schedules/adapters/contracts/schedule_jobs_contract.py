"""Generic tests every ScheduleJobs adapter must pass. Subclass and provide a `jobs` fixture: the adapter, with no job
registered."""

from naas_abi_core.services.work.schedules.domain.models import ScheduleJob


class ScheduleJobsContract:
    async def test_a_registered_job_is_listed_by_schedule_id(self, jobs):
        await jobs.register(ScheduleJob(7, "0 8 * * 1", "Europe/Paris"))
        await jobs.register(ScheduleJob(3, "@daily", "UTC"))

        assert await jobs.jobs() == [
            ScheduleJob(3, "@daily", "UTC"),
            ScheduleJob(7, "0 8 * * 1", "Europe/Paris"),
        ]

    async def test_registering_a_schedule_again_changes_its_times(self, jobs):
        await jobs.register(ScheduleJob(7, "0 8 * * 1", "Europe/Paris"))
        await jobs.register(ScheduleJob(7, "@hourly", "UTC"))

        assert await jobs.jobs() == [ScheduleJob(7, "@hourly", "UTC")]

    async def test_a_removed_job_goes_alone_and_removing_one_that_is_not_there_does_nothing(
        self, jobs
    ):
        await jobs.register(ScheduleJob(7, "0 8 * * 1", "Europe/Paris"))
        await jobs.register(ScheduleJob(8, "@daily", "UTC"))

        await jobs.remove(7)
        await jobs.remove(7)
        await jobs.remove(404)

        assert await jobs.jobs() == [ScheduleJob(8, "@daily", "UTC")]
