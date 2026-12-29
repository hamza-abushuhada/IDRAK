"""Long work on a file, kept out of the way of everybody else's requests."""
import asyncio
import contextvars
import time
from concurrent.futures import ThreadPoolExecutor
from functools import partial

LARGE_BYTES = 1024 * 1024
LARGE_ROWS = 5_000
LONGEST_TURN = 0.02
# Large files take turns: two at once would hold twice the memory and finish no sooner.
_large = ThreadPoolExecutor(1, thread_name_prefix="large-file")


async def run(large: bool, work, *args, **kwargs):
    if not large:
        return await asyncio.to_thread(work, *args, **kwargs)
    call = partial(contextvars.copy_context().run, work, *args, **kwargs)
    return await asyncio.get_running_loop().run_in_executor(_large, call)


class Turns:
    """A long loop on the main thread calls `rest()` at each step: every 20 ms the others get a turn."""

    def __init__(self) -> None:
        self.since = time.perf_counter()

    async def rest(self) -> None:
        if time.perf_counter() - self.since > LONGEST_TURN:
            await asyncio.sleep(0)
            self.since = time.perf_counter()
