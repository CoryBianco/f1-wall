"""Choices made on the phone remote, kept in settings.json so they survive a restart."""
import json
import pathlib

PATH = pathlib.Path(__file__).resolve().parent.parent / "settings.json"


class Settings:
    def __init__(self, path=PATH):
        self.path = pathlib.Path(path)
        try:
            self.data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self.data = {}

    def get(self, key, default=None):
        return self.data.get(key, default)

    def save(self, **values):
        self.data.update(values)
        try:
            self.path.write_text(json.dumps(self.data, indent=2), encoding="utf-8")
        except OSError as e:
            print(f"couldn't save settings: {e}", flush=True)
