"""Drives the real 2x2 panel wall from a Raspberry Pi 4 with hzeller's rpi-rgb-led-matrix library.

Untested until the hardware arrives. Four 128x64 panels are chained in one line and folded into
a 2x2 grid with the library's U-mapper, which gives a 256x128 canvas.
"""


class MatrixOutput:
    def __init__(self, brightness=60, panel_type="", gpio_slowdown=4, row_addr_type=0):
        from PIL import Image  # Pillow, installed on the Pi
        from rgbmatrix import RGBMatrix, RGBMatrixOptions

        o = RGBMatrixOptions()
        o.rows = 64
        o.cols = 128
        o.chain_length = 4
        o.parallel = 1
        o.hardware_mapping = "adafruit-hat"
        o.pixel_mapper_config = "U-mapper"
        o.brightness = brightness
        o.gpio_slowdown = gpio_slowdown
        o.row_address_type = row_addr_type
        # The library normally switches to an unprivileged user after setting up the GPIO pins. Stay as the
        # user we started as instead, so the remote can still save settings.json (port 80 is already open by then).
        o.drop_privileges = False
        if panel_type:
            o.panel_type = panel_type  # e.g. "FM6126A" for panels that need an init sequence
        self.Image = Image
        self.matrix = RGBMatrix(options=o)
        self.canvas = self.matrix.CreateFrameCanvas()

    def show(self, frame):
        img = self.Image.frombytes("RGB", (frame.width, frame.height), bytes(frame.buf))
        self.canvas.SetImage(img)
        self.canvas = self.matrix.SwapOnVSync(self.canvas)
