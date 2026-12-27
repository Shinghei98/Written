"""7e. Exercise the first cohort on eight already-started local worker threads.

Only the threads are reused. Each job gets a new store, ticket, archive reader
and simulated provider. The fixture accelerates dispatch time, so this checks
correctness under reuse, never throughput or Fargate startup time.
"""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stdout
import os
from pathlib import Path
from threading import Barrier, get_ident
from types import SimpleNamespace
from unittest import TestCase, skipUnless
from unittest.mock import patch

import rehearse_processing as processing
from aws.campus.recovery.cohort import with_spending

SLOTS, OWNERS = 8, 25


@skipUnless(os.getenv("WRITTEN_PGLITE") and os.getenv("WRITTEN_PROFILE_MODE") == processing.admission.US,
            "use the documented offline US fixture")
class WarmPool(TestCase):
    def test_ready_slots_reused_with_one_debit_and_receipt_per_student(self):
        asyncio.run(self.exercise())

    async def exercise(self):
        options = SimpleNamespace(pglite=Path(os.environ["WRITTEN_PGLITE"]))
        loop = asyncio.get_running_loop()
        # Use the same executor for readiness and processing.run's to_thread
        # calls. asyncio.run joins the threads even if an assertion fails.
        executor = ThreadPoolExecutor(max_workers=SLOTS)
        loop.set_default_executor(executor)
        ready = Barrier(SLOTS, timeout=15)

        def prewarm():
            ready.wait()
            return get_ident()

        async with processing.admission.local_database(options) as pool:
            self.enterContext(patch("socket.socket.connect", side_effect=AssertionError("offline")))
            self.enterContext(patch("subprocess.Popen", side_effect=AssertionError("no external commands")))
            self.enterContext(patch.object(processing.profile_worker.profile_job.prep.shutil, "which",
                                           return_value=None))
            threads = set(await asyncio.gather(*(asyncio.to_thread(prewarm) for _ in range(SLOTS))))
            self.assertEqual(len(threads), SLOTS)
            process = processing.process

            def run_on_ready_slot(sync):
                self.assertIn(get_ident(), threads)
                return process(sync)

            token, scripts = processing.admission.fixture()
            fixture = (token, with_spending(scripts, OWNERS))
            # The existing rehearsal requires a separate dispatcher approval
            # for each job, replays lost acknowledgments, checks all owner
            # receipts and denials, and checks the last ticket is retired.
            with (open(os.devnull, "w") as sink, redirect_stdout(sink),
                  patch.object(processing.admission, "fixture", return_value=fixture),
                  patch.object(processing, "WORKERS", SLOTS),
                  patch.object(processing, "process", run_on_ready_slot)):
                report = await processing.run(pool, OWNERS)
            self.assertEqual(report["committed_profiles"], OWNERS)
            self.assertEqual(report["cross_account_checks"], OWNERS)
            self.assertEqual(report["simulated_calls"], 2 * OWNERS)
            self.assertEqual(report["live_calls"], 0)
            sql = await pool.get()
            try:
                self.assertEqual(await sql("""
                    select json_build_array(count(*),count(distinct student),sum(units),count(actual))
                        as v from private.campus_spend_ledger
                """), [OWNERS, OWNERS, 3 * OWNERS, 0])
            finally:
                pool.put_nowait(sql)
