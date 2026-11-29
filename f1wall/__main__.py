"""F1 timing on a 256x128 LED wall.

  python -m f1wall --live                     follow the session that's on now (the default)
  python -m f1wall --live --delay 30 --record recordings/today.jsonl
  python -m f1wall --replay recordings/live-2026-11-29.jsonl --speed 4 --from-lap 40
  sudo .venv/bin/python -m f1wall --live --output matrix     (on the Pi)

Past races can be picked and played from the phone remote, which also switches back to live.
"""
import argparse
import time

from f1wall.library import Library
from f1wall.player import Player
from f1wall.render.frame import Frame
from f1wall.render.race_screen import RaceScreen
from f1wall.settings import Settings
from f1wall.web.server import WebServer

WIDTH, HEIGHT = 256, 128


def main():
    p = argparse.ArgumentParser(prog="f1wall", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    src = p.add_mutually_exclusive_group()
    src.add_argument("--replay", metavar="FILE", help="start by playing back a recording")
    src.add_argument("--live", action="store_true", help="start on the live session (the default)")
    p.add_argument("--speed", type=float, default=1.0, help="replay speed multiplier")
    p.add_argument("--from-lap", type=int, help="start the replay at this lap")
    p.add_argument("--loop", action="store_true", help="restart the replay when it ends")
    p.add_argument("--delay", type=float, default=0.0, help="live only: hold data back this many seconds to match a delayed stream")
    p.add_argument("--record", metavar="FILE", help="live only: also save the feed to this file")
    p.add_argument("--focus", metavar="TLA", help="driver to feature on the map (e.g. VER); default is the last one picked on the remote, else the leader")
    p.add_argument("--output", choices=["preview", "matrix"], default="preview", help="preview: browser only; matrix: also drive the LED panels")
    p.add_argument("--host", default="0.0.0.0", help="address the web server listens on; 127.0.0.1 keeps it to this computer")
    p.add_argument("--port", type=int, help="web server port for the remote and preview (default: 80 with --output matrix, else 8075)")
    p.add_argument("--fps", type=float, default=10)
    p.add_argument("--brightness", type=int, default=60, help="matrix brightness, 1-100")
    p.add_argument("--panel-type", default="", help="matrix panel init type, e.g. FM6126A")
    p.add_argument("--gpio-slowdown", type=int, default=4)
    p.add_argument("--row-addr-type", type=int, default=0)
    args = p.parse_args()

    settings = Settings()
    library = Library()
    player = Player(settings, library, args.focus or settings.get("focus"), args.delay, args.record)
    if args.replay:
        player.start_replay(args.replay, args.speed, None, args.from_lap, args.loop)
    else:
        player.start_live()

    # On the Pi the remote is the home page on the standard web port, so http://f1-wall.local opens it.
    # On a PC the home page stays the big preview of the wall.
    on_wall = args.output == "matrix"
    port = args.port or (80 if on_wall else 8075)
    outputs = [WebServer(player, WIDTH, HEIGHT, args.host, port, home="control" if on_wall else "preview")]
    if on_wall:
        from f1wall.output.matrix import MatrixOutput

        outputs.append(MatrixOutput(args.brightness, args.panel_type, args.gpio_slowdown, args.row_addr_type))

    screen = RaceScreen()
    frame = Frame(WIDTH, HEIGHT)
    tick = 1.0 / args.fps
    next_tick = time.monotonic()
    try:
        while True:
            race = player.tick()
            screen.label = player.label
            screen.render(frame, race)
            for out in outputs:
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
