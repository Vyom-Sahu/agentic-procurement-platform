"""Starts runs in the background of the api process.

The runner's slots make the tasks wait for their turn, so nothing is queued or repeated here. This
is why the api must run as a single process: another process would not share the slots.
"""

import asyncio
import logging
from collections.abc import Coroutine
from typing import Any
from uuid import UUID

from procurement.orchestration.runner import RunBusy, Runner
from procurement.schemas.domain import ApprovalDecision

logger = logging.getLogger(__name__)


class RunEngine:
    def __init__(self, runner: Runner) -> None:
        self._runner = runner
        # The event loop keeps only weak references to tasks.
        self._tasks: set[asyncio.Task[None]] = set()

    def dispatch_execute(self, run_id: UUID) -> None:
        self._start(run_id, self._runner.execute_run(run_id))

    def dispatch_resume(self, run_id: UUID, decision: ApprovalDecision) -> None:
        self._start(run_id, self._runner.resume_run(run_id, decision))

    def dispatch_resume_in_place(self, run_id: UUID) -> None:
        self._start(run_id, self._runner.resume_in_place(run_id))

    async def close(self) -> None:
        """Stop all streams. Their runs keep their status and continue after the next start."""
        for task in self._tasks:
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        await self._runner.close()

    def _start(self, run_id: UUID, work: Coroutine[Any, Any, None]) -> None:
        task = asyncio.create_task(self._supervise(run_id, work))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    @staticmethod
    async def _supervise(run_id: UUID, work: Coroutine[Any, Any, None]) -> None:
        try:
            await work
        except RunBusy as busy:
            logger.info("run %s skipped: %s", run_id, busy)
        except Exception:
            logger.exception("run %s stopped unexpectedly", run_id)
