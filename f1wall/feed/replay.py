import gzip
import json
import statistics
import time

from f1wall.util import parse_ts


def _lap_of(msg):
    if msg.get("kind") == "snapshot":
        lc = (msg.get("data") or {}).get("LapCount") or {}
    elif msg.get("topic") == "LapCount":
        lc = msg.get("data") or {}
    else:
        return None
    return lc.get("CurrentLap") if isinstance(lc, dict) else None


class Replay:
    """Plays back a recording made by f1wall.feed.record on its original timeline."""

    def __init__(self, path, speed=1.0, from_lap=None, loop=False):
        self.speed = speed
        self.loop = loop
        raw = []
        opener = gzip.open if str(path).endswith(".gz") else open
        with opener(path, "rt", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    raw.append(json.loads(line))
                except json.JSONDecodeError:  # a half-written last line while still recording
                    continue
        # The timeline is the feed's own timestamps. Snapshots only have a receive time, and the feed
        # runs behind receive time, so shift those back by the typical lag.
        lags = [parse_ts(m["recv"]) - parse_ts(m["ts"]) for m in raw[:500] if m.get("ts") and m.get("recv")]
        lag = statistics.median(lags) if lags else 0.0
        self.msgs = []
        last = 0.0
        for msg in raw:
            t = parse_ts(msg.get("ts"))
            if t is None:
                recv = parse_ts(msg.get("recv"))
                t = recv - lag if recv is not None else last
            last = max(last, t)  # never let the timeline run backwards
            self.msgs.append((last, msg))
        if not self.msgs:
            raise SystemExit(f"{path} has no messages")

        self.start_idx = 0
        if from_lap:
            for i, (_, msg) in enumerate(self.msgs):
                lap = _lap_of(msg)
                if lap is not None and lap >= from_lap:
                    self.start_idx = i
                    break
        self._restart()

    def _restart(self):
        self.i = 0
        self.t0 = self.msgs[self.start_idx][0]
        self.wall0 = time.monotonic()

    @property
    def done(self):
        return self.i >= len(self.msgs)

    def clock(self):
        return self.t0 + (time.monotonic() - self.wall0) * self.speed

    def set_speed(self, speed):
        """Change speed without jumping: carry on from the current replay time."""
        self.t0, self.wall0, self.speed = self.clock(), time.monotonic(), speed

    def close(self):
        pass

    def pending(self, now):
        """Messages due by `now`, as (timestamp, message). Everything before --from-lap comes out at once."""
        out = []
        while self.i < len(self.msgs) and (self.i < self.start_idx or self.msgs[self.i][0] <= now):
            out.append(self.msgs[self.i])
            self.i += 1
        if self.done and self.loop and not out:
            self._restart()
        return out
