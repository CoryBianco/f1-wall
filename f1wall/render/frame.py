import unicodedata

from f1wall.render.font import ADVANCE, GLYPHS


def plain(s):
    """Upper case without accents, which the pixel font doesn't have: 'São Paulo' -> 'SAO PAULO'."""
    s = unicodedata.normalize("NFKD", str(s).upper())
    return "".join(ch for ch in s if not unicodedata.combining(ch))


class Frame:
    """A width x height RGB pixel buffer: one byte each for R, G, B per LED, row by row."""

    def __init__(self, width=256, height=128):
        self.width = width
        self.height = height
        self.buf = bytearray(width * height * 3)
        self._blank = bytes(len(self.buf))

    def clear(self):
        self.buf[:] = self._blank

    def put(self, x, y, color):
        if 0 <= x < self.width and 0 <= y < self.height:
            i = (y * self.width + x) * 3
            self.buf[i : i + 3] = bytes(color)

    def rect(self, x, y, w, h, color):
        x0, x1 = max(0, x), min(self.width, x + w)
        y0, y1 = max(0, y), min(self.height, y + h)
        if x0 >= x1 or y0 >= y1:
            return
        row = bytes(color) * (x1 - x0)
        for yy in range(y0, y1):
            i = (yy * self.width + x0) * 3
            self.buf[i : i + len(row)] = row

    def text(self, s, x, y, color, scale=1):
        """Draw text in the 3x5 font; returns the x after the last character."""
        for ch in plain(s):
            glyph = GLYPHS.get(ch, GLYPHS["?"])
            for r, bits in enumerate(glyph):
                for b in range(3):
                    if bits >> (2 - b) & 1:
                        if scale == 1:
                            self.put(x + b, y + r, color)
                        else:
                            self.rect(x + b * scale, y + r * scale, scale, scale, color)
            x += ADVANCE * scale
        return x

    def text_center(self, s, y, color, scale=1, x0=0, width=None):
        """Draw text centred in the span x0 .. x0 + width (the whole frame by default)."""
        s = str(s)
        width = self.width if width is None else width
        return self.text(s, x0 + (width - (len(s) * ADVANCE * scale - scale)) // 2, y, color, scale)

    def text_right(self, s, right, y, color, scale=1):
        """Draw text so it ends at x = right (inclusive)."""
        s = str(s)
        return self.text(s, right + 1 + scale - len(s) * ADVANCE * scale, y, color, scale)
