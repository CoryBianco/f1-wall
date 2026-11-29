"""F1 timing on a 256x128 LED wall.

  python -m f1wall --replay recordings/live-2026-11-29.jsonl --speed 4 --from-lap 40
  python -m f1wall --live --delay 30 --record recordings/today.jsonl
  python -m f1wall --live --output matrix --panel-type FM6126A     (on the Pi)
"""
import argparse
import time

from f1wall.race import RaceModel
from f1wall.render.frame import Frame
from f1wall.render.race_screen import RaceScreen
from f1wall.state import FeedState

WIDTH, HEIGHT = 256, 128


def main():
    p = argparse.ArgumentParser(prog="f1wall", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    src = p.add_mutually_exclusive_group(required=True)
    src.add_argument("--replay", metavar="FILE", help="play back a recording")
    src.add_argument("--live", action="store_true", help="follow the session that's on now")
    p.add_argument("--speed", type=float, default=1.0, help="replay speed multiplier")
    p.add_argument("--from-lap", type=int, help="start the replay at this lap")
    p.add_argument("--loop", action="store_true", help="restart the replay when it ends")
    p.add_argument("--delay", type=float, default=0.0, help="live only: hold data back this many seconds to match a delayed stream")
    p.add_argument("--record", metavar="FILE", help="live only: also save the feed to this file")
    p.add_argument("--focus", metavar="TLA", help="driver to feature on the map (e.g. VER); default is the leader")
    p.add_argument("--output", choices=["emulator", "matrix"], default="emulator")
    p.add_argument("--port", type=int, default=8075, help="emulator port")
    p.add_argument("--fps", type=float, default=10)
    p.add_argument("--brightness", type=int, default=60, help="matrix brightness, 1-100")
    p.add_argument("--panel-type", default="", help="matrix panel init type, e.g. FM6126A")
    p.add_argument("--gpio-slowdown", type=int, default=4)
    p.add_argument("--row-addr-type", type=int, default=0)
    args = p.parse_args()

    if args.output == "matrix":
        from f1wall.output.matrix import MatrixOutput

        out = MatrixOutput(args.brightness, args.panel_type, args.gpio_slowdown, args.row_addr_type)
    else:
        from f1wall.output.emulator import EmulatorOutput

        out = EmulatorOutput(WIDTH, HEIGHT, args.port)

    if args.replay:
        from f1wall.feed.replay import Replay

        feed = Replay(args.replay, args.speed, args.from_lap, args.loop)
        label = "REPLAY"
    else:
        from f1wall.feed.live import LiveFeed

        feed = LiveFeed(args.delay, args.record)
        label = "LIVE"

    state = FeedState()
    race = RaceModel(state, args.focus)
    screen = RaceScreen(label)
    frame = Frame(WIDTH, HEIGHT)
    tick = 1.0 / args.fps
    next_tick = time.monotonic()
    try:
        while True:
            now = feed.clock()
            for t, msg in feed.pending(now):
                state.apply(msg)
                race.on_message(t, msg)
            race.update(now)
            screen.render(frame, race)
            out.show(frame)
            next_tick += tick
            delay = next_tick - time.monotonic()
            if delay > 0:
                time.sleep(delay)
            else:
                next_tick = time.monotonic()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
