"""The race layout for a 256x128 wall: track map on the left panel pair, timing tower on the right."""
import time

from f1wall.track import Track
from f1wall.util import seconds

WHITE = (237, 237, 237)
GREY = (138, 138, 138)
DIM = (80, 80, 80)
RED = (255, 42, 42)
GREEN = (43, 212, 90)
YELLOW = (255, 214, 0)
TYRE = {"S": (255, 42, 42), "M": (255, 214, 0), "H": (240, 240, 240), "I": (60, 200, 60), "W": (40, 120, 255), "?": GREY}
TRACK_COLOR = {
    "green": (58, 58, 58),
    "yellow": (110, 92, 0),
    "sc": (130, 74, 0),
    "vsc": (130, 74, 0),
    "vsc_ending": (130, 74, 0),
    "red": (130, 0, 0),
}

TRACK_BOX = (6, 18, 116, 92)
TOWER_X = 131
ROWS = 20


def fmt_gap(s):
    """Interval / gap strings from F1 ('+0.663', '1L', 'LAP 29') to at most 5 characters."""
    s = (s or "").strip()
    if not s or s.startswith("LAP"):
        return "-"
    if s.endswith("L"):
        return "+" + s.lstrip("+").replace(" ", "")[:4]
    v = seconds(s)
    if v is None:
        return s[:5]
    return f"+{v:.1f}" if v < 100 else f"+{v:.0f}"


def dim(color, f=0.35):
    return tuple(int(c * f) for c in color)


class RaceScreen:
    def __init__(self, label="LIVE"):
        self.label = label
        self._key = object()
        self._track = None

    def render(self, frame, race):
        frame.clear()
        self._map(frame, race)
        self._tower(frame, race)

    def _map(self, f, race):
        f.text(race.header(), 4, 3, WHITE, 2)
        lx = 123 - len(self.label) * 4
        f.rect(lx - 6, 7, 3, 3, RED)
        f.text(self.label, lx, 6, RED)

        key = race.circuit_key
        if key != self._key:
            self._key = key
            self._track = Track.load(key).fit(*TRACK_BOX)
        tr = self._track
        color = TRACK_COLOR.get(race.track_state, TRACK_COLOR["green"])
        for x, y in tr.pixels:
            f.put(x, y, color)
        sx, sy = tr.start
        f.rect(round(sx) - 1, round(sy) - 1, 3, 3, WHITE)

        for car in reversed(race.cars):  # leader drawn last, on top
            if car.progress is None:
                continue
            x, y = tr.at(car.progress)
            f.rect(round(x) - 1, round(y) - 1, 2, 2, dim(car.color) if car.in_pit else car.color)

        text, color = race.status_line()
        f.text(text[:15], 4, 114, color, 2)

    def _tower(self, f, race):
        x = TOWER_X
        for label, cx in (("P", x + 4), ("DRV", x + 13), ("INT", x + 35), ("GAP", x + 59), ("T", x + 75), ("+-", x + 90)):
            f.text(label, cx, 1, DIM)
        cars = race.cars
        rows = list(range(min(len(cars), ROWS)))
        if len(cars) > ROWS and int(time.monotonic() / 4) % 2:
            # more cars than rows: the last two rows take turns showing the tail of the field
            tail = len(cars) - (ROWS - 2)
            rows = rows[: ROWS - 2] + list(range(ROWS - 2 + tail - 2, ROWS - 2 + tail))
        for row, i in enumerate(rows):
            self._row(f, cars[i], i, x, 8 + row * 6)

    def _row(self, f, car, i, x, y):
        name = GREY if car.retired else WHITE
        f.text_right(str(car.pos), x + 7, y, GREY)
        f.rect(x + 9, y, 2, 5, dim(car.color) if car.retired else car.color)
        f.text(car.tla, x + 13, y, name)
        if car.retired:
            f.text_right("OUT", x + 46, y, GREY)
            return
        if car.in_pit:
            f.text_right("PIT", x + 46, y, YELLOW)
        else:
            f.text_right(fmt_gap(car.interval), x + 46, y, WHITE if i else GREY)
        f.text_right(fmt_gap(car.gap), x + 70, y, GREY)
        if car.compound:
            f.text(car.compound, x + 75, y, TYRE.get(car.compound, GREY))
            if car.tyre_age is not None:
                f.text_right(str(car.tyre_age)[:2], x + 87, y, GREY)
        if car.grid:
            d = car.grid - car.pos
            if d > 0:
                f.text(f"▲{d}", x + 90, y, GREEN)
            elif d < 0:
                f.text(f"▼{-d}", x + 90, y, RED)
            else:
                f.text("=", x + 90, y, DIM)
