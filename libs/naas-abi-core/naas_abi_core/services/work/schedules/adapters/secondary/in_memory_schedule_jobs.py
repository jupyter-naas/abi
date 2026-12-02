from naas_abi_core.services.work.schedules.domain.models import ScheduleJob


class InMemoryScheduleJobs:
    """The jobs that fire the schedules, kept here: nothing fires them by itself. A test calls `Schedules.fire` for
    a job, as a job runner would at its due times."""

    def __init__(self) -> None:
        self.registered: dict[int, ScheduleJob] = {}

    async def register(self, job: ScheduleJob) -> None:
        self.registered[job.schedule_id] = job

    async def remove(self, schedule_id: int) -> None:
        self.registered.pop(schedule_id, None)

    async def jobs(self) -> list[ScheduleJob]:
        return sorted(self.registered.values(), key=lambda job: job.schedule_id)
