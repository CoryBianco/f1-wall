"""Past races and sprints from OpenF1's free history, turned into recordings the wall can replay.

  python -m f1wall.library --list                 refresh and list the races OpenF1 has
  python -m f1wall.library --download 9662        download one race by its session key
  python -m f1wall.library --download-year 2025   every race and sprint of a season

Each download becomes library/<session key>.jsonl.gz in the same form as a live recording, so the
replay and everything on the wall work the same. OpenF1's history also has each car's real position
(about 3.7 a second), which replays use to put cars exactly where they were on the map.
"""
import argparse
import datetime
import gzip
import json
import pathlib
import queue
import re
import statistics
import threading
import time

from f1wall.openf1 import Locked, OpenF1
from f1wall.track import TRACKS
from f1wall.util import parse_ts

ROOT = pathlib.Path(__file__).resolve().parent.parent
LIBRARY = ROOT / "library"
RECORDINGS = ROOT / "recordings"
RECORDING_ID = re.compile(r"[A-Za-z0-9._-]+")
FIRST_YEAR = 2023  # OpenF1's history starts here
XY_HZ = 2.0  # car positions kept per second; the wall slides cars smoothly between them
LEAD_IN = 60.0  # seconds of grid before lights out
ENDPOINTS = ("drivers", "laps", "position", "intervals", "stints", "pit", "race_control", "starting_grid", "session_result")


def iso(t):
    return datetime.datetime.fromtimestamp(t, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def fmt_time(sec):
    """86.852 -> '1:26.852', 32.4 -> '32.400'."""
    if sec is None:
        return ""
    minutes, s = divmod(sec, 60)
    return f"{int(minutes)}:{s:06.3f}" if minutes else f"{s:.3f}"


def fmt_gap(v):
    """OpenF1 gaps (2.345, '+1 LAP', None) in F1's own style ('+2.345', '1L', '')."""
    if v is None or v == 0:
        return ""
    if isinstance(v, (int, float)):
        return f"+{v:.3f}"
    m = re.match(r"\+?(\d+) LAPS?", str(v).upper())
    return f"{m.group(1)}L" if m else str(v)


def track_change(row, current, yellows):
    """The track status (F1's codes) a race-control message moves to, or None if it doesn't change it."""
    cat = (row.get("category") or "").upper()
    flag = (row.get("flag") or "").upper()
    msg = (row.get("message") or "").upper()
    scope = (row.get("scope") or "").upper()
    neutralised = current in ("4", "5", "6", "7")
    if cat == "SAFETYCAR":
        if "VIRTUAL" in msg or "VSC" in msg:
            return "7" if "ENDING" in msg else "6"
        return "4" if "DEPLOYED" in msg else None
    if flag == "RED":
        return "5"
    if (flag in ("GREEN", "CLEAR") and scope == "TRACK") or "TRACK CLEAR" in msg:
        yellows.clear()
        return "1"
    if flag in ("YELLOW", "DOUBLE YELLOW") and scope == "SECTOR":
        yellows.add(row.get("sector"))
        return None if neutralised else "2"
    if flag == "CLEAR" and scope == "SECTOR":
        yellows.discard(row.get("sector"))
        return None if neutralised or yellows else "1"
    return None


def convert(meta, data, locations):
    """Turn one race's OpenF1 rows into a snapshot plus [(time, topic, delta)] in F1's live-timing form.

    meta: a catalogue entry. data: endpoint name -> rows. locations: car number -> [(t, x, y, z)] sorted.
    """
    drivers = {str(r["driver_number"]): r for r in data.get("drivers", [])}
    laps_by = {}
    for r in data.get("laps", []):
        laps_by.setdefault(str(r["driver_number"]), {})[r["lap_number"]] = r
    nums = sorted(set(drivers) | set(laps_by), key=int)

    # lights out: the earliest lap-1 start, or lap 2's start minus lap 1's time where lap 1 has no start
    starts = []
    for ls in laps_by.values():
        l1, l2 = ls.get(1), ls.get(2)
        if l1 and l1.get("date_start"):
            starts.append(parse_ts(l1["date_start"]))
        elif l1 and l2 and l2.get("date_start") and l1.get("lap_duration"):
            starts.append(parse_ts(l2["date_start"]) - l1["lap_duration"])
    t0 = min(starts) if starts else (parse_ts(meta.get("start")) or 0) + 180
    begin = t0 - LEAD_IN
    # race distance from the winner's result; OpenF1 also lists the winner's cool-down lap, with no time
    winner_laps = [r.get("number_of_laps") for r in data.get("session_result", []) if r.get("position") == 1]
    total_laps = winner_laps[0] if winner_laps and winner_laps[0] else max(
        (n for ls in laps_by.values() for n, r in ls.items() if r.get("lap_duration")), default=0)
    for ls in laps_by.values():
        for n in [n for n in ls if total_laps and n > total_laps]:
            del ls[n]

    seg_counts = []
    for s in (1, 2, 3):
        counts = [len(r.get(f"segments_sector_{s}") or []) for ls in laps_by.values() for r in ls.values()]
        counts = [c for c in counts if c]
        seg_counts.append(statistics.mode(counts) if counts else 8)

    # starting grid: OpenF1's grid if it has one, else the order just before lights out
    grid = {str(r["driver_number"]): r["position"] for r in data.get("starting_grid", []) if r.get("position")}
    before = {}
    for r in sorted(data.get("position", []), key=lambda r: r["date"]):
        if parse_ts(r["date"]) <= t0:
            before[str(r["driver_number"])] = r["position"]
    for num in nums:
        if num not in grid and num in before:
            grid[num] = before[num]
    for num in nums:  # anyone still missing goes to the back
        if num not in grid:
            grid[num] = max(grid.values(), default=0) + 1

    stints_by = {}
    for r in sorted(data.get("stints", []), key=lambda r: (r["driver_number"], r.get("stint_number") or 0)):
        stints_by.setdefault(str(r["driver_number"]), []).append(r)

    def stint_entry(r, age=None):
        start_age = r.get("tyre_age_at_start") or 0
        return {"Compound": r.get("compound") or "UNKNOWN", "TotalLaps": start_age if age is None else age, "New": "true" if start_age == 0 else "false"}

    rc_rows = sorted(data.get("race_control", []), key=lambda r: r.get("date") or "")
    early_rc = [r for r in rc_rows if (parse_ts(r.get("date")) or 0) < begin]

    def rc_entry(r):
        return {
            "Utc": (r.get("date") or "")[:19],
            "Lap": r.get("lap_number"),
            "Category": r.get("category"),
            "Flag": r.get("flag"),
            "Scope": r.get("scope"),
            "Sector": r.get("sector"),
            "RacingNumber": str(r["driver_number"]) if r.get("driver_number") else None,
            "Message": r.get("message") or "",
        }

    snapshot = {
        "SessionInfo": {
            "Meeting": {
                "Name": meta.get("name"),
                "Location": meta.get("location"),
                "Circuit": {"Key": meta.get("circuit_key"), "ShortName": meta.get("circuit")},
            },
            "Type": "Race",
            "Name": meta.get("session") or "Race",
            "StartDate": iso(t0),
        },
        "SessionStatus": {"Status": "Started"},
        "LapCount": {"CurrentLap": 1, "TotalLaps": total_laps},
        "TrackStatus": {"Status": "1"},
        "DriverList": {
            num: {
                "RacingNumber": num,
                "Tla": d.get("name_acronym") or num,
                "TeamColour": d.get("team_colour") or "AAAAAA",
                "FirstName": d.get("first_name") or "",
                "LastName": d.get("last_name") or "",
                "FullName": d.get("full_name") or "",
                "TeamName": d.get("team_name") or "",
            }
            for num, d in drivers.items()
        },
        "TimingData": {
            "Lines": {
                num: {
                    "RacingNumber": num,
                    "Position": str(grid[num]),
                    "ShowPosition": True,
                    "GapToLeader": "",
                    "IntervalToPositionAhead": {"Value": ""},
                    "NumberOfLaps": 0,
                    "InPit": False,
                    "Retired": False,
                    "Stopped": False,
                    "BestLapTime": {"Value": ""},
                    "LastLapTime": {"Value": ""},
                    "Sectors": [
                        {"Value": "", "PreviousValue": "", "OverallFastest": False, "PersonalFastest": False, "Segments": [{"Status": 0}] * n}
                        for n in seg_counts
                    ],
                }
                for num in nums
            }
        },
        "TimingAppData": {
            "Lines": {
                num: {"RacingNumber": num, "GridPos": str(grid[num]), "Stints": [stint_entry(stints_by[num][0])] if stints_by.get(num) else []}
                for num in nums
            }
        },
        "RaceControlMessages": {"Messages": [rc_entry(r) for r in early_rc]},
    }

    raw = []  # (time, kind, payload); "msg" payloads are ready, the rest are resolved in time order below

    def msg(t, topic, delta):
        raw.append((t, "msg", (topic, delta)))

    def line(num, delta):
        return {"Lines": {num: delta}}

    for r in data.get("position", []):
        t = parse_ts(r["date"])
        if t and t >= begin:
            msg(t, "TimingData", line(str(r["driver_number"]), {"Position": str(r["position"])}))

    for r in data.get("intervals", []):
        t = parse_ts(r["date"])
        if t and t >= begin:
            msg(t, "TimingData", line(str(r["driver_number"]), {"GapToLeader": fmt_gap(r.get("gap_to_leader")), "IntervalToPositionAhead": {"Value": fmt_gap(r.get("interval"))}}))

    last_lap_end = {}
    for num, ls in laps_by.items():
        prev_end = None
        for n in sorted(ls):
            r = ls[n]
            start = parse_ts(r.get("date_start")) or (t0 if n == 1 else prev_end)
            if start is None:
                continue
            sectors = [r.get("duration_sector_1"), r.get("duration_sector_2"), r.get("duration_sector_3")]
            lap_time = r.get("lap_duration") or (sum(sectors) if all(sectors) else None)
            nxt = parse_ts((ls.get(n + 1) or {}).get("date_start"))
            end = start + lap_time if lap_time else nxt
            raw.append((start, "lapstart", (num, n)))
            elapsed = 0.0
            for s, ds in enumerate(sectors):
                if not ds:
                    break
                statuses = (r.get(f"segments_sector_{s + 1}") or [])[: seg_counts[s]]
                for k, status in enumerate(statuses):  # spread the mini-sectors evenly through the sector
                    msg(start + elapsed + ds * (k + 1) / len(statuses), "TimingData",
                        line(num, {"Sectors": {str(s): {"Segments": {str(k): {"Status": status or 2048}}}}}))
                elapsed += ds
                raw.append((start + elapsed, "sector", (num, s, ds)))
            if end:
                raw.append((end, "lap", (num, n, lap_time)))
                last_lap_end[num] = end
            prev_end = end

    for num, stints in stints_by.items():
        for i, r in enumerate(stints[1:], 1):
            lap = (laps_by.get(num) or {}).get(r.get("lap_start"))
            t = parse_ts((lap or {}).get("date_start"))
            if t:
                msg(t, "TimingAppData", line(num, {"Stints": {str(i): stint_entry(r)}}))

    for r in data.get("pit", []):
        # OpenF1 stamps a stop when the car leaves the pit lane (checked against positions at Qatar 2026),
        # so the car was in the pit lane for the lane time *before* that.
        out_at = parse_ts(r.get("date"))
        lane = r.get("lane_duration") or r.get("pit_duration") or 22
        if not out_at or out_at < begin:
            continue
        num = str(r["driver_number"])
        msg(out_at - lane, "TimingData", line(num, {"InPit": True}))
        msg(out_at, "TimingData", line(num, {"InPit": False, "PitOut": True}))

    status, yellows = "1", set()
    for i, r in enumerate(rc_rows[len(early_rc):], len(early_rc)):
        t = parse_ts(r.get("date"))
        if not t:
            continue
        msg(t, "RaceControlMessages", {"Messages": {str(i): rc_entry(r)}})
        new = track_change(r, status, yellows)
        if new and new != status:
            status = new
            msg(t, "TrackStatus", {"Status": new})

    for r in data.get("session_result", []):
        num = str(r.get("driver_number"))
        if r.get("dnf") or r.get("dns"):
            msg(last_lap_end.get(num, t0) + 20, "TimingData", line(num, {"Retired": True}))

    finish = max(last_lap_end.values(), default=t0) + 120
    step = 1.0 / XY_HZ
    pointers = {num: 0 for num in locations}
    t = begin
    while t <= finish:
        entries = {}
        for num, pts in locations.items():
            i = pointers[num]
            while i + 1 < len(pts) and pts[i + 1][0] <= t:
                i += 1
            pointers[num] = i
            if pts and pts[i][0] <= t < pts[i][0] + 3:
                _, x, y, z = pts[i]
                if x or y:
                    entries[num] = {"X": x, "Y": y, "Z": z}
        if entries:
            msg(t, "Position", {"Position": [{"Timestamp": iso(t), "Entries": entries}]})
        t += step

    # second pass, in time order: sector colours, best laps, the lap counter and tyre ages depend on what came before
    raw.sort(key=lambda e: e[0])
    out = []
    best_sector = [None, None, None]
    pb_sector = {num: [None, None, None] for num in nums}
    pb_lap = {}
    last_values = {num: ["", "", ""] for num in nums}
    current_lap = 1
    for t, kind, p in raw:
        if t < begin:
            continue
        if kind == "msg":
            out.append((t, *p))
        elif kind == "lapstart":
            num, n = p
            if n > current_lap:
                current_lap = n
                out.append((t, "LapCount", {"CurrentLap": n}))
            cleared = {
                str(s): {"Value": "", "PreviousValue": last_values[num][s], "OverallFastest": False, "PersonalFastest": False,
                         "Segments": {str(k): {"Status": 0} for k in range(seg_counts[s])}}
                for s in range(3)
            }
            out.append((t, "TimingData", line(num, {"Sectors": cleared})))
        elif kind == "sector":
            num, s, ds = p
            overall = best_sector[s] is None or ds <= best_sector[s]
            personal = pb_sector[num][s] is None or ds <= pb_sector[num][s]
            if overall:
                best_sector[s] = ds
            if personal:
                pb_sector[num][s] = ds
            last_values[num][s] = fmt_time(ds)
            out.append((t, "TimingData", line(num, {"Sectors": {str(s): {"Value": fmt_time(ds), "OverallFastest": overall, "PersonalFastest": personal}}})))
        elif kind == "lap":
            num, n, lap_time = p
            delta = {"NumberOfLaps": n, "LastLapTime": {"Value": fmt_time(lap_time)}}
            if lap_time and (num not in pb_lap or lap_time < pb_lap[num]):
                pb_lap[num] = lap_time
                delta["BestLapTime"] = {"Value": fmt_time(lap_time), "Lap": n}
            out.append((t, "TimingData", line(num, delta)))
            for i, st in enumerate(stints_by.get(num, [])):
                if (st.get("lap_start") or 0) <= n <= (st.get("lap_end") or 10**6):
                    age = (st.get("tyre_age_at_start") or 0) + n - (st.get("lap_start") or 1) + 1
                    out.append((t, "TimingAppData", line(num, {"Stints": {str(i): {"TotalLaps": age}}})))
                    break
    return begin, snapshot, out


def write_recording(path, begin, snapshot, events):
    tmp = path.with_suffix(".tmp")
    with gzip.open(tmp, "wt", encoding="utf-8") as f:
        f.write(json.dumps({"recv": iso(begin), "kind": "snapshot", "data": snapshot}, separators=(",", ":")) + "\n")
        for t, topic, delta in events:
            stamp = iso(t)
            f.write(json.dumps({"recv": stamp, "kind": "feed", "topic": topic, "data": delta, "ts": stamp}, separators=(",", ":")) + "\n")
    tmp.replace(path)


def outline_from(laps_by, locations, winner):
    """One clean racing lap of the winner's positions, as a track outline (x, y, fraction of the lap)."""
    laps = laps_by.get(winner) or {}
    timed = [r for r in laps.values() if r.get("lap_duration") and r.get("date_start") and not r.get("is_pit_out_lap")]
    if not timed:
        return None
    median = statistics.median(r["lap_duration"] for r in timed)
    clean = [r for r in timed if abs(r["lap_duration"] - median) < 1.5 and r["lap_number"] > 3] or timed
    lap = sorted(clean, key=lambda r: abs(r["lap_number"] - len(laps) / 2))[0]
    start, dur = parse_ts(lap["date_start"]), lap["lap_duration"]
    pts = [[x, y, round((t - start) / dur, 5)] for t, x, y, _ in locations.get(winner, []) if start <= t <= start + dur and (x or y)]
    return pts if len(pts) > 50 else None


class Library:
    """The catalogue of past races, what's downloaded, and a background worker that does the downloading."""

    def __init__(self, root=LIBRARY, client=None, recordings=RECORDINGS):
        self.root = pathlib.Path(root)
        self.root.mkdir(exist_ok=True)
        self.recordings_dir = pathlib.Path(recordings)
        self._recording_info = {}  # file name -> (mtime, info)
        self.client = client or OpenF1()
        self.catalog_path = self.root / "catalog.json"
        try:
            self.races = json.loads(self.catalog_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self.races = []
        self.status = {}  # session key -> {"state": "queued" | "downloading" | "error", "detail": str}
        self.message = ""  # why the catalogue couldn't be refreshed, e.g. OpenF1 locked during a session
        self.refreshing = False
        self.on_downloaded = None  # called with (key, play) when a download finishes
        self.tasks = queue.Queue()
        threading.Thread(target=self._work, daemon=True).start()
        try:
            stale = time.time() - self.catalog_path.stat().st_mtime > 12 * 3600
        except OSError:
            stale = True
        if stale or not self.races:  # pick up newly finished races; keeps the old list if OpenF1 is locked
            self.queue_refresh()

    # ---- catalogue -----------------------------------------------------------------------

    def find(self, key):
        return next((r for r in self.races if r["key"] == key), None)

    def path(self, key):
        return self.root / f"{key}.jsonl.gz"

    def has(self, key):
        return self.path(key).exists()

    # ---- your own recordings (made with --record or f1wall.feed.record) ------------------------

    def recordings(self):
        """Recordings in recordings/, newest first, named from the session info at their start."""
        out = []
        files = list(self.recordings_dir.glob("*.jsonl")) + list(self.recordings_dir.glob("*.jsonl.gz"))
        for path in sorted(files, key=lambda p: p.stat().st_mtime, reverse=True):
            mtime = path.stat().st_mtime
            cached = self._recording_info.get(path.name)
            if not cached or cached[0] != mtime:
                cached = (mtime, self._describe(path))
                self._recording_info[path.name] = cached
            out.append({"id": path.name, **cached[1]})
        return out

    def recording_path(self, rec_id):
        if not isinstance(rec_id, str) or not RECORDING_ID.fullmatch(rec_id):
            return None
        path = self.recordings_dir / rec_id
        return path if path.is_file() and path.parent == self.recordings_dir else None

    @staticmethod
    def _describe(path):
        info = {"name": path.name, "session": "", "year": "", "laps": ""}
        try:
            opener = gzip.open if path.name.endswith(".gz") else open
            with opener(path, "rt", encoding="utf-8") as f:
                first = json.loads(f.readline())
            data = first.get("data") or {}
            si = data.get("SessionInfo") or {}
            lap = (data.get("LapCount") or {}).get("CurrentLap")
            info.update(
                name=(si.get("Meeting") or {}).get("Name") or path.name,
                session=si.get("Name") or "",
                year=str(si.get("StartDate") or "")[:4],
                laps=f"from lap {lap}" if lap and lap > 1 else "",
            )
        except (OSError, ValueError, AttributeError):
            pass
        return info

    def refresh(self):
        """Fetch every finished race and sprint since 2023 from OpenF1."""
        races, now = [], time.time()
        for year in range(FIRST_YEAR, datetime.datetime.now(datetime.timezone.utc).year + 1):
            meetings = {m["meeting_key"]: m for m in self.client.get("meetings", year=year)}
            for s in self.client.get("sessions", year=year, session_type="Race"):
                end = parse_ts(s.get("date_end"))
                if s.get("is_cancelled") or not end or end > now - 1800:  # skip cancelled and unfinished
                    continue
                m = meetings.get(s["meeting_key"], {})
                races.append({
                    "key": s["session_key"],
                    "year": s.get("year") or year,
                    "date": (s.get("date_start") or "")[:10],
                    "start": s.get("date_start"),
                    "name": m.get("meeting_name") or f"{s.get('country_name', '')} Grand Prix".strip(),
                    "location": s.get("location") or "",
                    "circuit": s.get("circuit_short_name") or "",
                    "circuit_key": s.get("circuit_key"),
                    "session": s.get("session_name") or "Race",
                })
        races.sort(key=lambda r: r["start"] or "", reverse=True)
        self.races = races
        self.catalog_path.write_text(json.dumps(races, indent=1), encoding="utf-8")

    # ---- downloading ---------------------------------------------------------------------

    def download(self, key, progress=lambda text: None):
        meta = self.find(key)
        if not meta:
            raise ValueError(f"no race with session key {key} in the catalogue")
        data = {}
        for i, endpoint in enumerate(ENDPOINTS, 1):
            progress(f"timing {i}/{len(ENDPOINTS) + 1}")
            data[endpoint] = self.client.get(endpoint, session_key=key)
        nums = sorted({str(r["driver_number"]) for r in data["drivers"]}, key=int)
        laps = data["laps"]
        lap_starts = [parse_ts(r["date_start"]) for r in laps if r.get("date_start")]
        lap_ends = [parse_ts(r["date_start"]) + r["lap_duration"] for r in laps if r.get("date_start") and r.get("lap_duration")]
        if not lap_starts:
            raise RuntimeError("OpenF1 has no lap data for this session yet")
        window = (iso(min(lap_starts) - 600), iso(max(lap_ends or lap_starts) + 300))
        locations = {}
        for i, num in enumerate(nums, 1):
            progress(f"car positions {i}/{len(nums)}")
            rows = self.client.get("location", session_key=key, driver_number=num, date__gte=window[0], date__lte=window[1])
            locations[num] = sorted((parse_ts(r["date"]), r.get("x") or 0, r.get("y") or 0, r.get("z") or 0) for r in rows if r.get("date"))
        progress("converting")
        begin, snapshot, events = convert(meta, data, locations)
        write_recording(self.path(key), begin, snapshot, events)

        # build this circuit's map outline if we don't have one yet
        track_file = TRACKS / f"{meta.get('circuit_key')}.json"
        if meta.get("circuit_key") and not track_file.exists():
            winner = next((str(r["driver_number"]) for r in data["session_result"] if r.get("position") == 1), nums[0] if nums else None)
            laps_by = {}
            for r in laps:
                laps_by.setdefault(str(r["driver_number"]), {})[r["lap_number"]] = r
            pts = outline_from(laps_by, locations, winner)
            if pts:
                TRACKS.mkdir(exist_ok=True)
                track_file.write_text(json.dumps({"name": meta.get("circuit"), "source": f"OpenF1 session {key}", "points": pts}), encoding="utf-8")

    def queue_refresh(self):
        if not self.refreshing:
            self.refreshing = True
            self.tasks.put(("refresh", None, False))

    def queue_download(self, key, play=False):
        if self.status.get(key, {}).get("state") in ("queued", "downloading"):
            return
        self.status[key] = {"state": "queued", "detail": "waiting"}
        self.tasks.put(("download", key, play))

    def _work(self):
        while True:
            try:
                task, key, play = self.tasks.get(timeout=600)
            except queue.Empty:
                if not self.races:  # e.g. OpenF1 was locked at startup: try again every 10 minutes
                    self.queue_refresh()
                continue
            try:
                if task == "refresh":
                    self.refresh()
                    self.message = ""
                elif task == "download":
                    def progress(text):
                        self.status[key] = {"state": "downloading", "detail": text}

                    self.download(key, progress)
                    self.status.pop(key, None)
                    if self.on_downloaded:
                        self.on_downloaded(key, play)
            except Locked:
                text = "OpenF1 is locked while a session is live. Try again after it ends."
                if task == "refresh":
                    self.message = text
                else:
                    self.status[key] = {"state": "error", "detail": text}
            except Exception as e:  # report it on the remote rather than killing the worker
                if task == "refresh":
                    self.message = f"Couldn't load the race list: {e}"
                else:
                    self.status[key] = {"state": "error", "detail": str(e)[:200]}
            finally:
                if task == "refresh":
                    self.refreshing = False


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--list", action="store_true", help="refresh the catalogue from OpenF1 and list it")
    p.add_argument("--download", type=int, metavar="KEY", help="download one race by session key")
    p.add_argument("--download-year", type=int, metavar="YEAR", help="download every race and sprint of a season")
    args = p.parse_args()
    lib = Library()
    if args.list or not lib.races:
        lib.refresh()
    if args.list:
        for r in lib.races:
            mark = "*" if lib.has(r["key"]) else " "
            print(f"{mark} {r['key']:>6}  {r['date']}  {r['name']} ({r['session']})")
    keys = []
    if args.download:
        keys.append(args.download)
    if args.download_year:
        keys += [r["key"] for r in lib.races if r["year"] == args.download_year and not lib.has(r["key"])]
    for key in keys:
        meta = lib.find(key) or {}
        print(f"{key} {meta.get('name')} {meta.get('session')}", flush=True)
        lib.download(key, lambda text: print(f"  {text}", end="\r", flush=True))
        size = lib.path(key).stat().st_size / 1e6
        print(f"  saved {lib.path(key).name} ({size:.1f} MB)          ", flush=True)


if __name__ == "__main__":
    main()
