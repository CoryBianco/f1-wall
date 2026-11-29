"""The race layout for a 256x128 wall: track map on the left panel pair, timing tower on the right."""
import bisect
import math
import time

from f1wall.track import Track
from f1wall.util import seconds

WHITE = (237, 237, 237)
GREY = (138, 138, 138)
REPLAY_BLUE = (74, 163, 255)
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

TRACK_EDGE = (30, 30, 30)
# mini-sector statuses from the feed: personal-best-or-slower yellow, personal best green, overall best purple, pit lane
SEGMENT = {2048: (230, 190, 0), 2049: (40, 210, 80), 2051: (190, 60, 255), 2064: (60, 90, 200)}

TRACK_BOX = (6, 15, 116, 89)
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


PURPLE = (190, 60, 255)
# 5x5 badges, one bit per pixel, most significant bit on the left
ICON = {
    "watch": (0b00100, 0b01110, 0b10101, 0b10001, 0b01110),  # stopwatch
    "alert": (0b11011, 0b11011, 0b11011, 0b11111, 0b11011),  # a filled box with a ! cut out of it
}


def icon(f, name, color, x, y):
    for r, bits in enumerate(ICON[name]):
        for b in range(5):
            if bits >> (4 - b) & 1:
                f.put(x + b, y + r, color)


GOLD = (255, 196, 40)
TROPHY = (
    "..#########..",
    "##.#######.##",
    "#..#######..#",
    "#..#######..#",
    ".#..#####..#.",
    "..#..###..#..",
    "......#......",
    "......#......",
    ".....###.....",
    "....#####....",
)


def draw_sprite(f, rows, x, y, color):
    for r, line in enumerate(rows):
        for c, ch in enumerate(line):
            if ch == "#":
                f.put(x + c, y + r, color)


def fmt_sector(s):
    """'32.414' stays as is; a sector over a minute becomes '1:02.3' to fit 6 characters."""
    v = seconds(s)
    if v is None:
        return s[:6]
    return f"{v:.3f}" if v < 60 else f"{int(v // 60)}:{v % 60:04.1f}"


def dim(color, f=0.35):
    return tuple(int(c * f) for c in color)


class RaceScreen:
    def __init__(self, label="LIVE"):
        self.label = label
        self._key = object()
        self._track = None

    def render(self, frame, race):
        frame.clear()
        if race.show_winner:
            self._winner(frame, race)
            return
        if race.show_podium:
            self._podium(frame, race)
        else:
            self._map(frame, race)
        self._tower(frame, race)

    def _winner(self, f, race):
        """Chequered flag: a waving flag on the left half, the winner on the right."""
        t = time.monotonic()
        f.rect(6, 8, 1, 113, GREY)  # flagpole
        for x in range(8, 120):
            phase = x / 16 - t * 4
            wave = round(math.sin(phase) * 5)
            shade = int(237 * (0.7 + 0.3 * math.cos(phase)))  # brighter where the cloth faces us
            for band in range(13):
                if ((x - 8) // 8 + band) % 2 == 0:
                    f.rect(x, 14 + band * 8 + wave, 1, 8, (shade, shade, shade))

        podium = race.podium()
        if not podium:
            return
        w = podium[0]
        f.text_center("WINNER", 8, GREY, 2, 128, 128)
        f.rect(164, 28, 6, 20, w.color)
        f.text(w.tla, 176, 28, WHITE, 4)
        if w.last_name:
            f.text_center(w.last_name.upper()[:15], 58, WHITE, 2, 128, 128)
        if w.team:
            f.text_center(w.team.upper()[:31], 76, GREY, 1, 128, 128)
        f.text_center(race.meeting_short(), 108, DIM, 1, 128, 128)

    def _podium(self, f, race):
        """After the race the map gives way to the podium and the fastest lap."""
        f.text(race.meeting_short(), 4, 2, WHITE, 2)
        self._badge(f, race, with_name=False)  # the name is already the heading

        podium = race.podium()
        base = 96
        # (finishing position, block x, block height): P2 on the left, P1 in the middle, P3 on the right
        for pos, bx, h in ((2, 9, 30), (1, 47, 42), (3, 85, 22)):
            if pos > len(podium):
                continue
            car = podium[pos - 1]
            f.rect(bx, base - h, 34, h, dim(car.color, 0.45))
            f.text_center(str(pos), base - h + 4, WHITE, 3, bx, 34)
            f.text_center(car.tla, base - h - 12, WHITE, 2, bx, 34)
        if podium:
            draw_sprite(f, TROPHY, 57, 28, GOLD)

        fl = race.fastest_car()
        if fl:
            icon(f, "watch", PURPLE, 4, 102)
            f.text(fl.tla, 12, 102, WHITE)
            f.text(fl.best_lap_text, 28, 102, PURPLE)
            f.text("FASTEST LAP", 64, 102, GREY)

        text, color = race.status_line()
        f.text(text[:15], 4, 116, color, 2)

    def _badge(self, f, race, with_name=True):
        """Top right: LIVE / REPLAY 2025 (or SPRINT), and under it the race's name."""
        live = self.label == "LIVE"
        if live:
            top = "LIVE SPRINT" if race.is_sprint else "LIVE"
        else:
            top = f"{'SPRINT' if race.is_sprint else 'REPLAY'} {race.year}".strip()
        f.text_right(top, 123, 2, RED if live else REPLAY_BLUE)
        if live:
            f.rect(123 - len(top) * 4 - 4, 3, 3, 3, RED)
        if with_name:
            f.text_right(race.meeting_short(), 123, 8, GREY)

    def _map(self, f, race):
        f.text(race.header(), 4, 2, WHITE, 2)
        self._badge(f, race)

        key = race.circuit_key
        if key != self._key:
            self._key = key
            self._track = Track.load(key).fit(*TRACK_BOX)
        tr = self._track
        feat = race.featured
        state = race.track_state

        # The track is 3 dots wide. Under green the centre stripe shows the featured car's mini-sectors
        # this lap (purple, green, yellow); under a flag the whole track takes the flag's colour.
        if state == "green":
            edge, base = TRACK_EDGE, TRACK_COLOR["green"]
        else:
            base = TRACK_COLOR.get(state, TRACK_COLOR["green"])
            edge = dim(base, 0.5)
        for x, y in tr.edge:
            f.put(x, y, edge)
        bounds = race.segment_bounds() if state == "green" and feat and feat.segments else None
        last = min(len(bounds) - 1, len(feat.segments)) - 1 if bounds else 0
        for x, y, t in tr.center:
            color = base
            if bounds:
                status = feat.segments[min(max(bisect.bisect_right(bounds, t) - 1, 0), last)]
                if status:
                    color = dim(SEGMENT.get(status, SEGMENT[2048]), 0.55)
            f.put(x, y, color)
        sx, sy = tr.start
        f.rect(round(sx) - 1, round(sy) - 1, 3, 3, WHITE)

        def where(car):
            # real coordinates when the data has them and we have the real outline; otherwise the estimate
            if car.xy is not None and not tr.placeholder:
                return tr.project(*car.xy)
            return tr.at(car.progress) if car.progress is not None else None

        for car in reversed(race.cars):  # leader drawn last, on top
            p = None if car is feat else where(car)
            if p:
                f.rect(round(p[0]) - 1, round(p[1]) - 1, 2, 2, dim(car.color) if car.in_pit else car.color)
        p = where(feat) if feat else None
        if p:  # the featured car is a bigger dot, drawn on top
            f.rect(round(p[0]) - 1, round(p[1]) - 1, 3, 3, feat.color)

        if feat:
            # the featured car's sector times: this lap's in colour, last lap's dimmed until it gets there
            f.rect(4, 106, 2, 5, feat.color)
            f.text(feat.tla, 8, 106, WHITE)
            for i, (value, prev, overall, personal) in enumerate(feat.sectors[:3]):
                x = 26 + i * 33
                if value:
                    f.text(fmt_sector(value), x, 106, SEGMENT[2051] if overall else SEGMENT[2049] if personal else SEGMENT[2048])
                elif prev:
                    f.text(fmt_sector(prev), x, 106, DIM)

        text, color = race.status_line()
        f.text(text[:15], 4, 116, color, 2)

    def _tower(self, f, race):
        x = TOWER_X
        for label, cx in (("P", x + 4), ("DRV", x + 13), ("INT", x + 41), ("GAP", x + 65), ("T", x + 81), ("+-", x + 96)):
            f.text(label, cx, 1, DIM)
        cars = race.cars
        rows = list(range(min(len(cars), ROWS)))
        if len(cars) > ROWS and int(time.monotonic() / 4) % 2:
            # more cars than rows: the last two rows take turns showing the tail of the field
            tail = len(cars) - (ROWS - 2)
            rows = rows[: ROWS - 2] + list(range(ROWS - 2 + tail - 2, ROWS - 2 + tail))
        feat = race.featured
        for row, i in enumerate(rows):
            y = 8 + row * 6
            if cars[i] is feat:
                # the featured car (the leader unless --focus) gets a band of its team colour behind its row
                f.rect(x - 2, y - 1, 127, 7, dim(cars[i].color, 0.3))
            self._row(f, cars[i], i, x, y)

    def _row(self, f, car, i, x, y):
        name = GREY if car.retired else WHITE
        f.text_right(str(car.pos), x + 7, y, GREY)
        f.rect(x + 9, y, 2, 5, dim(car.color) if car.retired else car.color)
        f.text(car.tla, x + 13, y, name)

        # badges after the name, like the TV graphics: red ! penalty, yellow ! under investigation,
        # purple stopwatch fastest lap. A driver with more than one cycles through them.
        badges = []
        if car.penalty:
            badges.append(("alert", RED))
        if car.investigation:
            badges.append(("alert", YELLOW))
        if car.fastest:
            badges.append(("watch", PURPLE))
        if badges:
            icon(f, *badges[int(time.monotonic() / 2) % len(badges)], x + 26, y)

        if car.retired:
            f.text_right("OUT", x + 52, y, GREY)
            return
        if car.in_pit:
            f.text_right("PIT", x + 52, y, YELLOW)
        else:
            f.text_right(fmt_gap(car.interval), x + 52, y, WHITE if i else GREY)
        f.text_right(fmt_gap(car.gap), x + 76, y, GREY)
        if car.compound:
            f.text(car.compound, x + 81, y, TYRE.get(car.compound, GREY))
            if car.tyre_age is not None:
                f.text_right(str(car.tyre_age)[:2], x + 93, y, GREY)
        if car.grid:
            d = car.grid - car.pos
            if d > 0:
                f.text(f"▲{d}", x + 96, y, GREEN)
            elif d < 0:
                f.text(f"▼{-d}", x + 96, y, RED)
            else:
                f.text("=", x + 96, y, DIM)
