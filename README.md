# F1 wall

Live F1 timing for a wall of LEDs: four 128×64 HUB75 panels in a 2×2 grid (256×128 LEDs), driven by a
Raspberry Pi 4. The left half shows a track map with every car moving around it, the lap counter and alerts. The
right half is a timing tower with interval, gap, tyre, tyre age and places gained.

Until the panels arrive, it runs in a browser emulator that draws the same 256×128 dots.

## Run it

```bash
py -3.12 -m venv .venv
.venv/Scripts/python -m pip install -r requirements.txt

# replay a recording in the emulator (http://localhost:8075)
.venv/Scripts/python -m f1wall --replay recordings/live-2026-11-29.jsonl --speed 4 --from-lap 40

# follow the session that's on now, 30 s behind to match a delayed stream, saving a copy
.venv/Scripts/python -m f1wall --live --delay 30 --record recordings/today.jsonl

# record a session without displaying it
.venv/Scripts/python -m f1wall.feed.record recordings/today.jsonl
```

On the Pi: `python -m f1wall --live --output matrix` (add `--panel-type FM6126A` if the panels need it).

## Where the data comes from

- **Timing:** F1's live timing feed (`livetiming.formula1.com/signalrcore`). It's unofficial and undocumented.
  The core topics (positions, gaps, laps, tyres, flags, race control) work without a login. Exact car
  coordinates (`Position.z`) and F1's archive of past sessions need an F1 TV login, so this project doesn't use them.
- **Car positions on the map** are estimated from mini-sector timing: each lap has about 26 mini-sectors, and
  the app learns how long each one takes, then moves each car smoothly between the ones it has passed.
- **Track outlines** come from one lap of OpenF1 location data, built once per circuit with
  `tools/make_track.py` and saved in `tracks/`. OpenF1's history is free, but it refuses requests while a
  session is live. Without an outline, the map falls back to an oval.

## Layout

```
f1wall/
  feed/record.py     connects to F1's feed; also a standalone recorder
  feed/live.py       live feed on a background thread, with optional stream delay
  feed/replay.py     plays back a recording on its original timeline
  state.py           applies F1's partial updates to build the current state of each topic
  race.py            order, gaps, tyres, map positions, overtakes, battles, flags, alerts
  track.py           loads outlines and fits them to the map area
  render/            pixel font, frame buffer, race screen layout
  output/            browser emulator, and the Pi's LED matrix output (untested until the hardware arrives)
tools/make_track.py  builds tracks/<circuit key>.json from OpenF1
```

## Alerts

- **Overtake:** a car gains a place in the top 10 and holds it for a second. Passes caused by pit stops or retirements don't count.
- **Battle:** a car in the top 10 is within 1.0 s of the car ahead at the end of two laps in a row.
- **Flags:** safety car, virtual safety car, red flag, back to green, and the chequered flag with the winner.
