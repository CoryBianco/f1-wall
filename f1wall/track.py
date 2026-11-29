"""Circuit outlines, and mapping 'fraction of the lap' to a pixel on the wall.

Outlines live in tracks/<circuit key>.json as {"name": ..., "points": [[x, y, t], ...]}, where t runs 0..1
through one lap measured by time, starting at the finish line. tools/make_track.py builds them from OpenF1.
"""
import bisect
import json
import math
import pathlib

TRACKS = pathlib.Path(__file__).resolve().parent.parent / "tracks"


class Track:
    def __init__(self, points, name="", rotation=None):
        self.points = points
        self.name = name
        self.rotation = rotation

    @classmethod
    def load(cls, key):
        path = TRACKS / f"{key}.json"
        if key is not None and path.exists():
            data = json.loads(path.read_text(encoding="utf-8"))
            return cls(data["points"], data.get("name", ""), data.get("rotation"))
        return cls.placeholder()

    @classmethod
    def placeholder(cls):
        """A plain oval, used until a real outline exists for the circuit."""
        n = 200
        pts = [[math.cos(2 * math.pi * i / n) * 1.6, math.sin(2 * math.pi * i / n), i / n] for i in range(n)]
        return cls(pts, "placeholder", rotation=0)

    def fit(self, x, y, w, h):
        return FittedTrack(self, x, y, w, h)


class FittedTrack:
    """The outline scaled and rotated to fill a box on the wall, with a lookup from lap fraction to pixel."""

    def __init__(self, track, bx, by, bw, bh):
        pts = [(p[0], -p[1]) for p in track.points]  # F1 y points up; screen y points down
        angles = [track.rotation] if track.rotation is not None else range(0, 180, 3)
        best, best_deg = None, 0
        for deg in angles:
            a = math.radians(deg)
            ca, sa = math.cos(a), math.sin(a)
            rot = [(px * ca - py * sa, px * sa + py * ca) for px, py in pts]
            xs, ys = [p[0] for p in rot], [p[1] for p in rot]
            w, h = (max(xs) - min(xs)) or 1, (max(ys) - min(ys)) or 1
            scale = min((bw - 1) / w, (bh - 1) / h)
            if best is None or scale > best[0] * 1.001:
                best, best_deg = (scale, rot, min(xs), min(ys), w, h), deg
        scale, rot, mx, my, w, h = best
        ox = bx + (bw - 1 - w * scale) / 2
        oy = by + (bh - 1 - h * scale) / 2
        self.xy = [(ox + (px - mx) * scale, oy + (py - my) * scale) for px, py in rot]
        self.ts = [p[2] for p in track.points]
        self.placeholder = track.name == "placeholder"
        self._transform = (math.radians(best_deg), scale, mx, my, ox, oy)

        # Rasterise the centre line densely (no gaps between samples), remembering how far round the
        # lap each pixel is so it can be coloured by mini-sector.
        center = {}
        n = len(self.xy)
        for i in range(n):
            (x0, y0), (x1, y1) = self.xy[i], self.xy[(i + 1) % n]
            t0, t1 = self.ts[i], (self.ts[i + 1] if i + 1 < n else 1.0)
            steps = int(math.hypot(x1 - x0, y1 - y0) * 2) + 1
            for s in range(steps):
                f = s / steps
                p = (round(x0 + (x1 - x0) * f), round(y0 + (y1 - y0) * f))
                center.setdefault(p, t0 + (t1 - t0) * f)
        self.center = [(x, y, t) for (x, y), t in center.items()]
        # the track's edges: everything one pixel either side of the centre line, so it's 3 dots wide
        self.edge = sorted(
            {(x + dx, y + dy) for x, y in center for dx in (-1, 0, 1) for dy in (-1, 0, 1)} - center.keys()
        )
        self.start = self.at(0.0)

    def project(self, x, y):
        """Pixel position of a point in the track's own coordinates (the same ones car positions use)."""
        a, scale, mx, my, ox, oy = self._transform
        px, py = x, -y
        rx, ry = px * math.cos(a) - py * math.sin(a), px * math.sin(a) + py * math.cos(a)
        return ox + (rx - mx) * scale, oy + (ry - my) * scale

    def at(self, frac):
        """Pixel position (floats) of a car `frac` of the way around the lap."""
        frac %= 1.0
        i = bisect.bisect_right(self.ts, frac) - 1
        j = (i + 1) % len(self.ts)
        t0, t1 = self.ts[i], self.ts[j] if j else 1.0
        f = 0.0 if t1 <= t0 else (frac - t0) / (t1 - t0)
        (x0, y0), (x1, y1) = self.xy[i], self.xy[j]
        return x0 + (x1 - x0) * f, y0 + (y1 - y0) * f
