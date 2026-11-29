"""Shows the wall in a browser: a tiny local web server that serves the latest frame for emulator.html to draw."""
import http.server
import pathlib
import threading

PAGE = pathlib.Path(__file__).with_name("emulator.html")


class EmulatorOutput:
    def __init__(self, width, height, port=8075):
        self.width, self.height = width, height
        self.frame = bytes(width * height * 3)
        out = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                if self.path.split("?")[0] == "/frame":
                    body, ctype = out.frame, "application/octet-stream"
                elif self.path in ("/", "/index.html"):
                    body, ctype = PAGE.read_bytes(), "text/html; charset=utf-8"
                else:
                    self.send_error(404)
                    return
                self.send_response(200)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Width", str(out.width))
                self.send_header("X-Height", str(out.height))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", port), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        print(f"Emulator running at http://localhost:{port}", flush=True)

    def show(self, frame):
        self.frame = bytes(frame.buf)
