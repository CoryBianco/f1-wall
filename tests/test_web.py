import json
import pathlib
import sys
import tempfile
import unittest
import urllib.error
import urllib.request

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

from f1wall.player import Player  # noqa: E402
from f1wall.settings import Settings  # noqa: E402
from f1wall.web.server import WebServer  # noqa: E402


class FakeLibrary:
    on_downloaded = None
    races = [{"key": 9662, "year": 2025, "date": "2025-11-30", "name": "Qatar Grand Prix", "session": "Race", "location": "Lusail"}]
    status = {}
    message = ""
    refreshing = False

    def find(self, key):
        return next((r for r in self.races if r["key"] == key), None)

    def has(self, key):
        return False

    def recordings(self):
        return []

    def recording_path(self, rec_id):
        return None


class WebServerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.settings = Settings(pathlib.Path(self.tmp.name) / "settings.json")
        self.player = Player(self.settings, FakeLibrary())
        self.servers = []

    def tearDown(self):
        for s in self.servers:
            s.server.shutdown()
            s.server.server_close()
        self.tmp.cleanup()

    def start(self, home):
        web = WebServer(self.player, 256, 128, host="127.0.0.1", port=0, home=home, announce=False)
        self.servers.append(web)
        return f"http://127.0.0.1:{web.port}"

    def get(self, url):
        with urllib.request.urlopen(url, timeout=5) as r:
            return r.read().decode()

    def post(self, base, path, body):
        req = urllib.request.Request(f"{base}{path}", data=json.dumps(body).encode(), method="POST")
        with urllib.request.urlopen(req, timeout=5) as r:
            return json.load(r)

    def post_focus(self, base, tla):
        return self.post(base, "/api/focus", {"tla": tla})

    def test_home_page_is_the_remote_on_the_wall(self):
        base = self.start("control")
        self.assertIn("Wall remote", self.get(base + "/"))
        self.assertIn("F1 wall emulator", self.get(base + "/preview"))
        self.assertIn("Wall remote", self.get(base + "/control"))

    def test_home_page_is_the_preview_on_a_pc(self):
        base = self.start("preview")
        self.assertIn("F1 wall emulator", self.get(base + "/"))
        self.assertIn("Wall remote", self.get(base + "/control"))

    def test_focus_is_set_saved_and_validated(self):
        base = self.start("control")
        self.assertEqual(self.post_focus(base, "ver")["focus"], "VER")
        self.assertEqual(Settings(self.settings.path).get("focus"), "VER")
        self.assertIsNone(self.post_focus(base, None)["focus"])
        with self.assertRaises(urllib.error.HTTPError) as err:
            self.post_focus(base, "<script>")
        self.assertEqual(err.exception.code, 400)

    def test_races_watched_and_play_requests(self):
        base = self.start("control")
        races = json.loads(self.get(base + "/api/races"))["races"]
        self.assertEqual([(r["key"], r["watched"], r["downloaded"]) for r in races], [(9662, False, False)])
        self.post(base, "/api/watched", {"key": 9662, "watched": True})
        self.assertTrue(json.loads(self.get(base + "/api/races"))["races"][0]["watched"])
        self.assertTrue(self.post(base, "/api/play", {"key": 9662})["downloading"])
        self.assertEqual(self.player.commands.get_nowait(), ("play", {"key": 9662, "speed": None}))
        for path, body in (("/api/play", {"key": 1}), ("/api/speed", {"speed": 3}), ("/api/watched", {"key": "x"})):
            with self.subTest(path=path), self.assertRaises(urllib.error.HTTPError) as err:
                self.post(base, path, body)
            self.assertEqual(err.exception.code, 400)


if __name__ == "__main__":
    unittest.main()
