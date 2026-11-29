"""The wall's web server.

  /                  the remote on the Pi (so http://f1-wall.local opens it); the preview on a PC
  /control           the phone remote: featured driver, past races, playback
  /preview           a live preview of the wall, drawn dot for dot
  /frame             the latest frame as raw RGB bytes (what the previews draw)
  GET  /api/state    what's showing: live or a replay, the running order, the featured driver
  GET  /api/races    the race library: every race and sprint since 2023, downloaded and watched flags
  POST /api/focus    {"tla": "VER"} to feature a driver, {"tla": null} to follow the leader
  POST /api/play     {"key": 9662} to play a past race (downloading it first if needed),
                     or {"recording": "live-2026-11-29.jsonl"} to play one of your own recordings
  POST /api/live     {} to go back to live timing
  POST /api/speed    {"speed": 4} replay speed: 1, 2, 4 or 8
  POST /api/watched  {"key": 9662, "watched": true}
  POST /api/races/refresh  {} to reload the race list from OpenF1
"""
import http.server
import json
import pathlib
import re
import socket
import threading

from f1wall.player import SPEEDS

HERE = pathlib.Path(__file__).resolve().parent
PAGE_FILES = {"preview": "emulator.html", "control": "control.html"}
TLA = re.compile(r"[A-Za-z]{3}")


def lan_address():
    """This machine's address on the local network, for the phone to connect to. Sends nothing."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.254.254.254", 1))
            return s.getsockname()[0]
    except OSError:
        return None


class BadRequest(Exception):
    pass


class WebServer:
    def __init__(self, player, width, height, host="0.0.0.0", port=8075, home="preview", announce=True):
        self.player = player
        self.library = player.library
        self.width, self.height = width, height
        self.frame = bytes(width * height * 3)
        pages = {"/preview": PAGE_FILES["preview"], "/control": PAGE_FILES["control"]}
        pages["/"] = pages["/index.html"] = PAGE_FILES[home]
        web = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                path = self.path.split("?")[0]
                if path == "/frame":
                    web._send(self, web.frame, "application/octet-stream", {"X-Width": web.width, "X-Height": web.height})
                elif path == "/api/state":
                    web._json(self, web.state())
                elif path == "/api/races":
                    web._json(self, web.races())
                elif path in pages:
                    web._send(self, (HERE / pages[path]).read_bytes(), "text/html; charset=utf-8")
                else:
                    self.send_error(404)

            def do_POST(self):
                path = self.path.split("?")[0]
                action = web.actions().get(path)
                if not action:
                    self.send_error(404)
                    return
                try:
                    length = min(int(self.headers.get("Content-Length") or 0), 4096)
                    body = json.loads(self.rfile.read(length) or b"{}")
                    if not isinstance(body, dict):
                        raise BadRequest("expected a JSON object")
                    web._json(self, action(body))
                except (ValueError, BadRequest) as e:
                    self.send_error(400, str(e)[:100])

            def log_message(self, *args):
                pass

        self.server = http.server.ThreadingHTTPServer((host, port), Handler)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        if announce:
            lan = lan_address() if host in ("0.0.0.0", "") else None
            base = f"http://{lan or 'localhost'}" + ("" if self.port == 80 else f":{self.port}")
            remote = "/" if home == "control" else "/control"
            preview = "/" if home == "preview" else "/preview"
            print(f"Wall preview: {base}{preview}", flush=True)
            print(f"Phone remote: {base}{remote}", flush=True)

    @staticmethod
    def _send(handler, body, ctype, headers=None):
        handler.send_response(200)
        handler.send_header("Content-Type", ctype)
        handler.send_header("Content-Length", str(len(body)))
        handler.send_header("Cache-Control", "no-store")
        for k, v in (headers or {}).items():
            handler.send_header(k, str(v))
        handler.end_headers()
        handler.wfile.write(body)

    def _json(self, handler, data):
        self._send(handler, json.dumps(data).encode(), "application/json")

    def show(self, frame):
        self.frame = bytes(frame.buf)

    # ---- actions ---------------------------------------------------------------------------

    def actions(self):
        return {
            "/api/focus": self._focus,
            "/api/play": self._play,
            "/api/live": self._live,
            "/api/speed": self._speed,
            "/api/watched": self._watched,
            "/api/races/refresh": self._refresh,
        }

    def _race_key(self, body):
        key = body.get("key")
        if not isinstance(key, int) or not self.library or not self.library.find(key):
            raise BadRequest("unknown race")
        return key

    def _focus(self, body):
        tla = body.get("tla")
        if tla is not None and not (isinstance(tla, str) and TLA.fullmatch(tla)):
            raise BadRequest("tla must be a three-letter driver code or null")
        self.player.set_focus(tla.upper() if tla else None)
        return self.state()

    def _play(self, body):
        speed = body.get("speed")
        if speed is not None and speed not in SPEEDS:
            raise BadRequest("unsupported speed")
        if "recording" in body:  # one of your own recordings
            path = self.library.recording_path(body["recording"]) if self.library else None
            if not path:
                raise BadRequest("unknown recording")
            self.player.request("play_file", path=path, speed=speed)
            return {"ok": True, "downloading": False}
        key = self._race_key(body)
        self.player.request("play", key=key, speed=speed)
        return {"ok": True, "downloading": not self.library.has(key)}

    def _live(self, body):
        self.player.request("live")
        return {"ok": True}

    def _speed(self, body):
        speed = body.get("speed")
        if speed not in SPEEDS:
            raise BadRequest("unsupported speed")
        self.player.request("speed", speed=speed)
        return {"ok": True}

    def _watched(self, body):
        key = self._race_key(body)
        self.player.set_watched(key, bool(body.get("watched")))
        return {"ok": True}

    def _refresh(self, body):
        if self.library:
            self.library.queue_refresh()
        return {"ok": True}

    # ---- views -----------------------------------------------------------------------------

    def state(self):
        p = self.player
        race = p.race
        cars = list(race.cars)  # the main loop swaps in a new list every frame; take one snapshot
        featured = race.featured
        meta = self.library.find(p.replay_key) if self.library and p.replay_key else None
        if meta:
            replay = {"key": meta["key"], "name": meta["name"], "year": meta["year"], "session": meta["session"]}
        elif p.mode == "replay":  # one of your own recordings: name it from the session itself
            info = race.state.get("SessionInfo", {}) or {}
            replay = {"key": None, "recording": p.replay_file, "name": (info.get("Meeting") or {}).get("Name") or "Recording", "year": race.year, "session": info.get("Name") or "Race"}
        else:
            replay = None
        return {
            "mode": p.mode,
            "speed": p.speed,
            "speeds": list(SPEEDS),
            "replay": replay,
            "session": race.meeting_short(),
            "header": race.header(),
            "focus": race.focus,
            "featured": featured.tla if featured else None,
            "drivers": [
                {"tla": c.tla, "pos": c.pos, "name": c.last_name, "team": c.team, "color": "#%02x%02x%02x" % c.color, "retired": c.retired}
                for c in cars
            ],
        }

    def races(self):
        lib = self.library
        if not lib:
            return {"races": [], "recordings": [], "message": "The race library isn't available.", "refreshing": False}
        watched = self.player.watched()
        return {
            "races": [
                {
                    "key": r["key"],
                    "year": r["year"],
                    "date": r["date"],
                    "name": r["name"],
                    "session": r["session"],
                    "location": r["location"],
                    "downloaded": lib.has(r["key"]),
                    "watched": r["key"] in watched,
                    "status": lib.status.get(r["key"]),
                }
                for r in lib.races
            ],
            "recordings": lib.recordings(),
            "message": lib.message,
            "refreshing": lib.refreshing,
        }
