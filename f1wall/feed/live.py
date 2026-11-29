import asyncio
import collections
import json
import queue
import statistics
import sys
import threading
import time

from f1wall.feed.record import connect_and_stream
from f1wall.util import parse_ts


class LiveFeed:
    """Streams F1 live timing on a background thread.

    `delay` holds every message back by that many seconds so the wall matches a delayed TV stream.
    """

    def __init__(self, delay=0.0, record_path=None):
        self.delay = delay
        self.record_path = record_path
        self.q = queue.Queue()
        self.buf = collections.deque()
        self.lags = collections.deque(maxlen=200)
        self.offset = 0.0
        threading.Thread(target=lambda: asyncio.run(self._run()), daemon=True).start()

    async def _run(self):
        rec = open(self.record_path, "a", encoding="utf-8") if self.record_path else None

        def on_message(msg):
            if rec:
                rec.write(json.dumps(msg, separators=(",", ":")) + "\n")
                rec.flush()
            self.q.put(msg)

        while True:
            try:
                await connect_and_stream(on_message)
                print("live feed closed, reconnecting", file=sys.stderr, flush=True)
            except Exception as e:
                print(f"live feed error {e!r}, reconnecting", file=sys.stderr, flush=True)
            await asyncio.sleep(3)

    def clock(self):
        # The feed's own timestamps run behind the moment messages arrive (about 15 s in Nov 2026),
        # so the clock runs on the feed's timeline: wall time minus that lag, minus any stream delay.
        return time.time() - self.delay - self.offset

    def pending(self, now):
        while True:
            try:
                msg = self.q.get_nowait()
            except queue.Empty:
                break
            recv = parse_ts(msg.get("recv")) or time.time()
            ts = parse_ts(msg.get("ts"))
            if ts is not None:
                self.lags.append(recv - ts)
                self.offset = statistics.median(self.lags)
            self.buf.append((recv, ts, msg))
        out = []
        release = time.time() - self.delay
        while self.buf and self.buf[0][0] <= release:
            recv, ts, msg = self.buf.popleft()
            out.append((ts if ts is not None else recv - self.offset, msg))
        return out
