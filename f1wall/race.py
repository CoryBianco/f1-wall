"""Turns raw live-timing topics into what the wall shows: order, gaps, tyres, car positions and alerts."""
import collections
import dataclasses
import re
import time

from f1wall.util import hex_rgb, items, parse_ts, seconds, seq

COMPOUND = {"SOFT": "S", "MEDIUM": "M", "HARD": "H", "INTERMEDIATE": "I", "WET": "W"}
TRACK_STATE = {"1": "green", "2": "yellow", "4": "sc", "5": "red", "6": "vsc", "7": "vsc_ending"}
PIT_LANE = 2064  # mini-sector status for a car in the pit lane

GREEN = (43, 212, 90)
AMBER = (255, 176, 0)
ORANGE = (255, 140, 0)
RED = (255, 42, 42)
YELLOW = (255, 214, 0)
WHITE = (237, 237, 237)

CAR_REF = re.compile(r"\b(\d{1,2}) \(([A-Z]{3})\)")  # "CAR 18 (STR)", "CARS 41 (LIN) AND 30 (LAW)"
TIME_PENALTY = re.compile(r"(\d+) SECOND TIME PENALTY")
STOP_GO = re.compile(r"STOP[ /-]?(AND )?GO")


def steward_action(text):
    """Classify a stewards' race-control message.

    Returns ("investigation" | "cleared" | "penalty" | "served", detail) or None for anything else.
    """
    t = text.upper()
    if "DELETED" in t:  # track-limits lap deletions name cars too, but aren't steward decisions
        return None
    if "PENALTY SERVED" in t:
        return "served", None
    m = TIME_PENALTY.search(t)
    if m and "GRID" not in t:
        return "penalty", f"{m.group(1)}S"
    if "DRIVE THROUGH" in t:
        return "penalty", "DT"
    if STOP_GO.search(t) and "PENALTY" in t:
        return "penalty", "SG"
    if "NO FURTHER" in t or "NO INVESTIGATION" in t:
        return "cleared", None
    if "UNDER INVESTIGATION" in t or "WILL BE INVESTIGATED" in t or " NOTED" in t:
        return "investigation", None
    return None


@dataclasses.dataclass
class Car:
    num: str
    tla: str
    color: tuple
    pos: int
    gap: str
    interval: str
    laps: int
    in_pit: bool
    retired: bool
    compound: str
    tyre_age: object
    grid: object
    progress: object = None  # 0..1 around the lap, estimated from mini-sectors
    segments: list = dataclasses.field(default_factory=list)  # mini-sector statuses this lap, in order
    sectors: list = dataclasses.field(default_factory=list)  # (value, previous value, overall best, personal best)
    best_lap: object = None  # seconds
    best_lap_text: str = ""  # as F1 sends it, e.g. "1:26.852"
    fastest: bool = False  # holds the fastest lap of the session
    last_name: str = ""
    team: str = ""
    xy: object = None  # real track coordinates when the data has them (replays from OpenF1, F1 TV feeds)
    investigation: bool = False  # noted or under investigation by the stewards
    penalty: object = None  # e.g. "5S", "DT", "SG" until served


@dataclasses.dataclass
class Alert:
    text: str
    color: tuple


class RaceModel:
    ALERT_SECONDS = 4.0  # wall-clock time each alert stays up
    TAKEOVER_SECONDS = 12.0  # how long the chequered-flag winner screen fills the wall
    XY_LAG = 0.5  # show real positions this far behind, so there's always a next sample to slide towards
    SETTLE_SECONDS = 1.0  # an order change must hold this long before it counts as an overtake

    def __init__(self, state, focus=None):
        self.state = state
        self.focus = focus.upper() if focus else None  # driver to feature on the map; the leader if unset
        self.cars = []
        self.battles = []
        self.now = 0.0
        # mini-sector tracking
        self.offsets = None
        self.nseg = 0
        self.seg_dur = []
        self.seg_known = []
        self.seg_last = {}
        self.xy = {}  # car number -> (previous, latest) position samples as (t, x, y)
        # event tracking
        self.was_in_pit = {}
        self.pit_until = {}
        self.prev_laps = {}
        self.lap_intervals = collections.defaultdict(lambda: collections.deque(maxlen=2))
        self.battle_keys = set()
        self.battle_alerted = {}
        self.pending_order = None
        self.pending_since = 0.0
        self.stable_order = None
        self.prev_track = None
        self.rc_seen = None
        self.stewards = {}  # car number -> {"inv": bool, "pen": "5S" | "DT" | "SG" | None}
        self.finished = False
        self.takeover_until = 0.0
        self.alerts = collections.deque()
        self.alert = None
        self.alert_until = 0.0

    # ---- mini-sectors -------------------------------------------------------------------

    def _ensure_segments(self):
        if self.offsets is not None:
            return True
        lines = (self.state.get("TimingData", {}) or {}).get("Lines") or {}
        for line in lines.values():
            if not isinstance(line, dict):
                continue
            sectors = seq(line.get("Sectors"))
            counts = [len(seq(s.get("Segments"))) for s in sectors if isinstance(s, dict)]
            if counts and all(counts):
                self.offsets = [sum(counts[:i]) for i in range(len(counts))]
                self.nseg = sum(counts)
                lap = seconds(((line.get("LastLapTime") or {}).get("Value"))) or 90.0
                self.seg_dur = [lap / self.nseg] * self.nseg
                self.seg_known = [False] * self.nseg
                return True
        return False

    def on_message(self, t, msg):
        """Called for every feed message in order, after it's applied to the state, with its timestamp.

        Learns where each car is on the lap: from real coordinates when the feed has them, otherwise
        from mini-sector timing.
        """
        if msg.get("kind") == "snapshot":
            # Everything in a snapshot (the state F1 sends when we connect) happened before we joined:
            # take it as the new baseline instead of announcing it, even if frames already ran without data.
            self.rc_seen = None
            self.prev_track = None
            self.stable_order = self.pending_order = None
            return
        if msg.get("kind") != "feed":
            return
        if msg.get("topic") in ("Position", "Position.z"):
            self._positions(t, self.state.get(msg["topic"], {}))
            return
        if msg.get("topic") != "TimingData":
            return
        lines = (msg.get("data") or {}).get("Lines")
        if not isinstance(lines, dict) or not self._ensure_segments():
            return
        for num, line in lines.items():
            if not isinstance(line, dict):
                continue
            for s, sector in items(line.get("Sectors")):
                if not isinstance(sector, dict) or s >= len(self.offsets):
                    continue
                for k, seg in items(sector.get("Segments")):
                    status = seg.get("Status") if isinstance(seg, dict) else None
                    if status:
                        self._segment(num, self.offsets[s] + k, t, status)

    def _segment(self, num, g, t, status):
        if g >= self.nseg:
            return
        prev = self.seg_last.get(num)
        if prev and status != PIT_LANE:
            gp, tp = prev
            d = t - tp
            if g == (gp + 1) % self.nseg and 0.3 < d < 20:
                self.seg_dur[g] = d if not self.seg_known[g] else self.seg_dur[g] * 0.8 + d * 0.2
                self.seg_known[g] = True
        self.seg_last[num] = (g, t)

    def _positions(self, t, data):
        for batch in (data.get("Position") or []) if isinstance(data, dict) else []:
            ts = parse_ts(batch.get("Timestamp")) or t
            for num, e in (batch.get("Entries") or {}).items():
                if isinstance(e, dict) and (e.get("X") or e.get("Y")):
                    cur = (ts, e["X"], e["Y"])
                    prev = self.xy.get(num)
                    self.xy[num] = (prev[1] if prev else cur, cur)

    def _xy(self, num, now):
        """Where a car is, sliding smoothly between the last two position samples (shown one sample behind)."""
        pair = self.xy.get(num)
        if not pair:
            return None
        (t0, x0, y0), (t1, x1, y1) = pair
        show = now - self.XY_LAG
        if show - t1 > 5:  # no recent position: the car has stopped reporting
            return None
        f = 1.0 if t1 <= t0 else min(max((show - t0) / (t1 - t0), 0.0), 1.0)
        return x0 + (x1 - x0) * f, y0 + (y1 - y0) * f

    def _progress(self, num, now):
        last = self.seg_last.get(num)
        if not last or not self.nseg:
            return None
        g, t = last
        lap = sum(self.seg_dur)
        done = sum(self.seg_dur[: g + 1])
        nxt = self.seg_dur[(g + 1) % self.nseg]
        elapsed = min(max(now - t, 0.0), nxt * 0.95)  # don't run past the next mini-sector we haven't seen yet
        return ((done + elapsed) / lap) % 1.0

    # ---- per-frame update -----------------------------------------------------------

    def update(self, now):
        self.now = now
        wall = time.monotonic()
        drivers = self.state.get("DriverList", {})
        lines = (self.state.get("TimingData", {}) or {}).get("Lines") or {}
        app = (self.state.get("TimingAppData", {}) or {}).get("Lines") or {}

        cars = []
        for num, line in lines.items():
            if not isinstance(line, dict) or not line.get("Position"):
                continue
            d = drivers.get(num) or {}
            a = app.get(num) or {}
            stints = seq(a.get("Stints"))
            last = stints[-1] if stints and isinstance(stints[-1], dict) else {}
            grid = a.get("GridPos")
            segments, sectors = [], []
            for s in seq(line.get("Sectors")):
                if not isinstance(s, dict):
                    continue
                segments += [(g.get("Status") or 0) if isinstance(g, dict) else 0 for g in seq(s.get("Segments"))]
                sectors.append((s.get("Value") or "", s.get("PreviousValue") or "", bool(s.get("OverallFastest")), bool(s.get("PersonalFastest"))))
            cars.append(
                Car(
                    num=num,
                    tla=d.get("Tla") or num,
                    color=hex_rgb(d.get("TeamColour")),
                    pos=int(line.get("Position") or 99),
                    gap=line.get("GapToLeader") or "",
                    interval=(line.get("IntervalToPositionAhead") or {}).get("Value") or "",
                    laps=line.get("NumberOfLaps") or 0,
                    in_pit=bool(line.get("InPit")),
                    retired=bool(line.get("Retired") or line.get("Stopped")),
                    compound=COMPOUND.get(str(last.get("Compound") or "").upper(), "") if last else "",
                    tyre_age=last.get("TotalLaps"),
                    grid=int(grid) if str(grid or "").isdigit() and int(grid) > 0 else None,
                    segments=segments,
                    sectors=sectors,
                    best_lap=seconds((line.get("BestLapTime") or {}).get("Value")),
                    best_lap_text=(line.get("BestLapTime") or {}).get("Value") or "",
                    last_name=str(d.get("LastName") or ""),
                    team=str(d.get("TeamName") or ""),
                )
            )
        cars.sort(key=lambda c: c.pos)
        for c in cars:
            c.progress = None if c.retired else self._progress(c.num, now)
            c.xy = None if c.retired else self._xy(c.num, now)
            if c.in_pit:
                self.pit_until[c.num] = float("inf")
            elif self.was_in_pit.get(c.num):
                self.pit_until[c.num] = now + 30
            self.was_in_pit[c.num] = c.in_pit
        self.cars = cars

        self._battles(now)
        self._overtakes(now)
        self._track_status()
        self._race_control()

        timed = [c for c in cars if c.best_lap]
        fastest = min(timed, key=lambda c: c.best_lap) if timed else None
        for c in cars:
            c.fastest = c is fastest
            s = self.stewards.get(c.num) or {}
            c.investigation = bool(s.get("inv"))
            c.penalty = s.get("pen")

        if self.alert is None or wall >= self.alert_until:
            self.alert = None
            if self.alerts:
                self.alert = self.alerts.popleft()
                self.alert_until = wall + self.ALERT_SECONDS

    def _pitting(self, car, now):
        return car.in_pit or car.retired or self.pit_until.get(car.num, 0) > now

    def _push(self, text, color, urgent=False):
        if urgent:
            self.alerts.clear()
            self.alert = None
        self.alerts.append(Alert(text[:15], color))
        while len(self.alerts) > 3:
            self.alerts.popleft()

    def _battles(self, now):
        for c in self.cars:
            prev = self.prev_laps.get(c.num)
            if prev is not None and c.laps > prev:
                iv = seconds(c.interval)
                self.lap_intervals[c.num].append(iv if iv is not None else 99.0)
            self.prev_laps[c.num] = c.laps
        battles = []
        for ahead, c in zip(self.cars[:10], self.cars[1:10]):
            hist = self.lap_intervals[c.num]
            iv = seconds(c.interval)
            if (
                len(hist) == 2
                and max(hist) < 1.0
                and iv is not None
                and iv < 1.2
                and not self._pitting(c, now)
                and not self._pitting(ahead, now)
            ):
                battles.append((ahead, c, iv))
        keys = {(a.num, c.num) for a, c, _ in battles}
        for a, c, _ in battles:
            key = (a.num, c.num)
            # announce a battle once; if the gap flickers over 1.2 s and back, don't announce it again for 5 minutes
            if key not in self.battle_keys and now - self.battle_alerted.get(key, -1e9) > 300:
                self._push(f"BATTLE FOR P{a.pos}", AMBER)
                self.battle_alerted[key] = now
        self.battle_keys = keys
        self.battles = battles

    def _overtakes(self, now):
        order = [c.num for c in self.cars]
        if order != self.pending_order:
            self.pending_order, self.pending_since = order, now
            return
        if now - self.pending_since < self.SETTLE_SECONDS or order == self.stable_order:
            return
        old, self.stable_order = self.stable_order, order
        if old is None:
            return
        by_num = {c.num: c for c in self.cars}
        old_pos = {n: i for i, n in enumerate(old)}
        for i, num in enumerate(order[:10]):
            car = by_num[num]
            if num not in old_pos or old_pos[num] <= i or self._pitting(car, now):
                continue
            passed = [
                n for n in old[: old_pos[num]]
                if n in by_num and order.index(n) > i and not self._pitting(by_num[n], now)
            ]
            if passed:
                self._push(f"{car.tla} TAKES P{i + 1}", GREEN)

    def _track_status(self):
        status = TRACK_STATE.get(str((self.state.get("TrackStatus", {}) or {}).get("Status")), "green")
        prev, self.prev_track = self.prev_track, status
        if prev is None or status == prev:
            return
        if status == "sc":
            self._push("SAFETY CAR", ORANGE, urgent=True)
        elif status == "vsc":
            self._push("VIRTUAL SC", ORANGE, urgent=True)
        elif status == "red":
            self._push("RED FLAG", RED, urgent=True)
        elif status == "green" and prev in ("sc", "vsc", "vsc_ending", "red"):
            self._push("GREEN FLAG", GREEN, urgent=True)

    def _race_control(self):
        msgs = seq((self.state.get("RaceControlMessages", {}) or {}).get("Messages"))
        first = self.rc_seen is None  # messages already there when we joined: apply them, but don't announce
        for m in msgs[0 if first else self.rc_seen:]:
            if not isinstance(m, dict):
                continue
            if m.get("Flag") == "CHEQUERED":
                if not self.finished and not first:
                    if self.is_race:
                        self.takeover_until = time.monotonic() + self.TAKEOVER_SECONDS  # the winner screen
                    else:
                        self._push("CHEQUERED FLAG", WHITE, urgent=True)
                self.finished = True
            elif m.get("Category") != "Flag":
                self._stewards(m.get("Message") or "", announce=not first)
        self.rc_seen = len(msgs)

    def _stewards(self, text, announce):
        action = steward_action(text)
        if not action:
            return
        kind, detail = action
        for num, tla in CAR_REF.findall(text.upper()):
            s = self.stewards.setdefault(num, {"inv": False, "pen": None})
            if kind == "investigation":
                s["inv"] = True
            elif kind == "cleared":
                s["inv"] = False
            elif kind == "penalty":
                s["inv"], s["pen"] = False, detail
                if announce:
                    self._push(f"PENALTY {tla}", RED)
            elif kind == "served":
                s["pen"] = None

    # ---- what to show -----------------------------------------------------------------

    @property
    def circuit_key(self):
        info = self.state.get("SessionInfo", {}) or {}
        return ((info.get("Meeting") or {}).get("Circuit") or {}).get("Key")

    @property
    def track_state(self):
        return self.prev_track or "green"

    @property
    def is_race(self):
        """Races and sprints; F1 marks both as Type "Race"."""
        return (self.state.get("SessionInfo", {}) or {}).get("Type") == "Race"

    @property
    def is_sprint(self):
        return (self.state.get("SessionInfo", {}) or {}).get("Name") == "Sprint"

    @property
    def year(self):
        start = str((self.state.get("SessionInfo", {}) or {}).get("StartDate") or "")
        return start[:4] if start[:4].isdigit() else ""

    @property
    def show_winner(self):
        return time.monotonic() < self.takeover_until

    @property
    def show_podium(self):
        return self.finished and self.is_race

    def podium(self):
        return [c for c in self.cars if not c.retired][:3]

    def fastest_car(self):
        return next((c for c in self.cars if c.fastest), None)

    def meeting_short(self, limit=11):
        """'Qatar Grand Prix' -> 'QATAR GP'; falls back to the venue when that's too long ('JEDDAH GP')."""
        meeting = (self.state.get("SessionInfo", {}) or {}).get("Meeting") or {}
        name = str(meeting.get("Name") or "").upper().replace("GRAND PRIX", "GP").strip()
        if len(name) <= limit:
            return name
        venue = str(meeting.get("Location") or "").upper()
        return (f"{venue} GP" if len(venue) + 3 <= limit else venue)[:limit]

    @property
    def featured(self):
        """The car whose mini-sectors and sector times the map shows: --focus if it's running, else the leader."""
        if self.focus:
            for c in self.cars:
                if c.tla == self.focus and not c.retired:
                    return c
        return self.cars[0] if self.cars else None

    def segment_bounds(self):
        """Where each mini-sector starts and ends, as fractions of a lap (by time), or None until known."""
        if not self.nseg:
            return None
        lap, acc, out = sum(self.seg_dur), 0.0, [0.0]
        for d in self.seg_dur:
            acc += d
            out.append(acc / lap)
        return out

    def header(self):
        info = self.state.get("SessionInfo", {}) or {}
        if info.get("Type") == "Race":
            lc = self.state.get("LapCount", {}) or {}
            if lc.get("CurrentLap"):
                return f"LAP {lc['CurrentLap']}/{lc.get('TotalLaps', '?')}"
        return str(info.get("Name") or "F1").upper()[:9]

    def status_line(self):
        if self.alert:
            return self.alert.text, self.alert.color
        state = self.track_state
        if state == "yellow":
            return "YELLOW FLAG", YELLOW
        if state == "sc":
            return "SAFETY CAR", ORANGE
        if state == "vsc":
            return "VIRTUAL SC", ORANGE
        if state == "vsc_ending":
            return "VSC ENDING", ORANGE
        if state == "red":
            return "RED FLAG", RED
        if self.finished:
            return "CHEQUERED FLAG", WHITE
        if self.battles:
            a, c, iv = self.battles[0]
            return f"P{a.pos} {a.tla} {c.tla} {iv:.1f}", AMBER
        return "GREEN FLAG", (30, 158, 69)
