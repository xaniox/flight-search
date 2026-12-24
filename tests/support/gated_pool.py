"""A thread pool for tests that hold their workers until the pool is shut down.

A fake transport calls ``gate.hold()``: the worker waits until the code under
test shuts the pool down. The pool first drops the queued jobs, if the code
asks for that, and only then releases the held workers, so a test sees exactly
which queued jobs still ran. The bounded wait only reports a broken test.
"""

from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor

BROKEN_TEST_SECONDS = 10


class Gate:
    def __init__(self, *, interrupt_at: int | None = None, running: int = 0):
        # ``interrupt_at``: the submit that raises KeyboardInterrupt, after
        # ``running`` held workers have started.
        self.interrupt_at = interrupt_at
        self.running = running
        self.started = threading.Semaphore(0)
        self.release = threading.Event()

    def hold(self) -> None:
        self.started.release()
        assert self.release.wait(BROKEN_TEST_SECONDS), "the pool was never shut down"

    def pool(self) -> type[ThreadPoolExecutor]:
        gate = self

        class GatedPool(ThreadPoolExecutor):
            submitted = 0

            def submit(self, fn, /, *args, **kwargs):
                self.submitted += 1
                if self.submitted == gate.interrupt_at:
                    for _ in range(gate.running):
                        assert gate.started.acquire(timeout=BROKEN_TEST_SECONDS)
                    raise KeyboardInterrupt
                return super().submit(fn, *args, **kwargs)

            def shutdown(self, wait=True, *, cancel_futures=False):
                super().shutdown(wait=False, cancel_futures=cancel_futures)
                gate.release.set()
                super().shutdown(wait=wait)

        return GatedPool
