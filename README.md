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

On the Pi, as root (the LED library needs it, and it lets the remote use port 80):

```bash
sudo .venv/bin/python -m f1wall --live --output matrix   # add --panel-type FM6126A if the panels need it
```

## Phone remote

The wall runs a small web server and prints its addresses when it starts. The remote lets you pick which
driver the map follows (their mini-sectors, sector times and highlighted row), or follow the leader.

| Where it runs | Remote | Wall preview |
|---|---|---|
| On the Pi (`--output matrix`), port 80 | `http://f1-wall.local/` | `http://f1-wall.local/preview` |
| On a PC, port 8075 | `http://<PC address>:8075/control` | `http://localhost:8075/` |

`f1-wall.local` works when the Pi's hostname is `f1-wall` (set it in Raspberry Pi Imager when writing the SD
card); Raspberry Pi OS announces the name on the network by itself. Add the page to your phone's home screen
so you don't have to type it.

The choice is saved in `settings.json` and survives restarts. `--focus VER` on the command line overrides it.
The server has no password, so it's meant for a home network; `--host 127.0.0.1` keeps it to the machine
itself, and `--port` picks another port. On Windows, the first run asks whether Python may accept connections
on private networks; allow it for the phone to connect.

## Past races

The remote's **Races** tab lists every race and sprint since 2023 from OpenF1's free history, by season, with
no results shown. **Play** downloads a race (about a minute, a few MB) and plays it on the wall; the remote then
shows speed buttons (1×, 2×, 4×, 8×) and **Back to live**. Each race has a **Watched** toggle, and a race marks
itself watched when its replay reaches the chequered flag. Replays put the cars where they really were, because
OpenF1's history includes each car's position on track.

Downloads are kept in `library/`. From the command line:

```bash
.venv/Scripts/python -m f1wall.library --list              # refresh and list races (* = downloaded)
.venv/Scripts/python -m f1wall.library --download 9662     # one race, by session key
.venv/Scripts/python -m f1wall.library --download-year 2025
```

OpenF1 refuses all requests without a paid key while any session is live, so the list and downloads only
work between sessions. Races already downloaded play any time.

## Where the data comes from

- **Timing:** F1's live timing feed (`livetiming.formula1.com/signalrcore`). It's unofficial and undocumented.
  The core topics (positions, gaps, laps, tyres, flags, race control) work without a login. Exact car
  coordinates (`Position.z`) and F1's archive of past sessions need an F1 TV login, so this project doesn't use them.
- **Car positions on the map** are estimated from mini-sector timing: each lap has about 26 mini-sectors, and
  the app learns how long each one takes, then moves each car smoothly between the ones it has passed.
- **Track outlines** come from one lap of OpenF1 location data, built once per circuit with
  `tools/make_track.py` (or when a race from that circuit is downloaded) and saved in `tracks/`. OpenF1's
  history is free, but it refuses requests while a session is live. Without an outline, the map falls back
  to an oval.

## Credits

The track outlines in `tracks/` are derived from [OpenF1](https://openf1.org) data, © OpenF1, licensed under
[CC BY-NC-SA 4.0](https://creativecommons.org/licenses/by-nc-sa/4.0/). This is a personal, non-commercial
project and isn't associated with Formula 1 or the FIA.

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
