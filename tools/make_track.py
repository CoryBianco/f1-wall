"""Build tracks/<circuit key>.json from one clean race lap of OpenF1 location data.

  python tools/make_track.py --year 2025 --circuit Lusail
  python tools/make_track.py --year 2025 --all

OpenF1's history is free, but it refuses all requests while a session is live.
"""
import argparse
import json
import pathlib
import statistics
import sys
import time
import urllib.parse
import urllib.request

API = "https://api.openf1.org/v1"
TRACKS = pathlib.Path(__file__).resolve().parent.parent / "tracks"
sys.path.insert(0, str(TRACKS.parent))

from f1wall.openf1 import SSL  # noqa: E402
from f1wall.util import parse_ts  # noqa: E402


def get(endpoint, **params):
    query = "&".join(f"{k}={urllib.parse.quote(str(v), safe=':-.T')}" for k, v in params.items() if v is not None)
    # OpenF1 range filters look like date>=...; they go into the query unescaped
    url = f"{API}/{endpoint}?{query}".replace("__gte=", ">=").replace("__lte=", "<=")
    req = urllib.request.Request(url, headers={"User-Agent": "f1-wall"})
    for attempt in range(4):
        try:
            with urllib.request.urlopen(req, timeout=60, context=SSL) as r:
                time.sleep(0.4)  # stay under the free tier's 3 requests a second
                return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code == 429 and attempt < 3:
                time.sleep(3)
                continue
            raise SystemExit(f"{url}\n-> HTTP {e.code}: {e.read()[:300].decode(errors='replace')}")
    return []


def build(session):
    key = session["session_key"]
    laps = [l for l in get("laps", session_key=key) if l.get("lap_duration") and not l.get("is_pit_out_lap")]
    if not laps:
        print(f"  no laps for session {key}")
        return
    median = statistics.median(l["lap_duration"] for l in laps)
    # a lap near the median time, mid-race, from any driver: clean and representative
    clean = [l for l in laps if abs(l["lap_duration"] - median) < 1.5 and 5 < l["lap_number"]]
    lap = sorted(clean or laps, key=lambda l: abs(l["lap_number"] - 20))[0]
    start = parse_ts(lap["date_start"])
    end = start + lap["lap_duration"]
    pts = get(
        "location",
        session_key=key,
        driver_number=lap["driver_number"],
        date__gte=lap["date_start"],
        date__lte=time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(end + 1)),
    )
    out = []
    for p in pts:
        t = parse_ts(p["date"])
        if t is None or not (start <= t <= end) or (p["x"] == 0 and p["y"] == 0):
            continue
        out.append([p["x"], p["y"], round((t - start) / lap["lap_duration"], 5)])
    if len(out) < 50:
        print(f"  only {len(out)} location points for session {key}, skipped")
        return
    TRACKS.mkdir(exist_ok=True)
    path = TRACKS / f"{session['circuit_key']}.json"
    path.write_text(
        json.dumps({"name": session["circuit_short_name"], "source": f"OpenF1 session {key}, lap {lap['lap_number']}, car {lap['driver_number']}", "points": out}),
        encoding="utf-8",
    )
    print(f"  {path.name}: {session['circuit_short_name']}, {len(out)} points")


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--year", type=int, required=True)
    p.add_argument("--circuit", help="circuit short name, e.g. Lusail")
    p.add_argument("--all", action="store_true", help="every circuit raced that year")
    args = p.parse_args()
    sessions = get("sessions", year=args.year, session_name="Race")
    if args.circuit:
        sessions = [s for s in sessions if s["circuit_short_name"].lower() == args.circuit.lower()]
    elif not args.all:
        raise SystemExit("pass --circuit NAME or --all")
    if not sessions:
        raise SystemExit("no matching race sessions")
    for s in sessions:
        print(f"{s['circuit_short_name']} (circuit {s['circuit_key']})")
        build(s)


if __name__ == "__main__":
    main()
