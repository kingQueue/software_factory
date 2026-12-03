import json
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit
from runtime import ROOT


def serve(log, port):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            u = urlsplit(self.path)
            if u.path in ("/", "/lab.js", "/lab.css"):
                file = ROOT / "ui" / ({"/": "index.html"}.get(u.path, u.path[1:]))
                data = file.read_bytes()
                self.send_response(200)
                self.send_header(
                    "Content-Type",
                    {
                        ".html": "text/html",
                        ".css": "text/css",
                        ".js": "text/javascript",
                    }[file.suffix]
                    + "; charset=utf-8",
                )
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
            elif u.path == "/events":
                try:
                    cursor = int(
                        self.headers.get("Last-Event-ID")
                        or parse_qs(u.query).get("after", [0])[0]
                    )
                except ValueError:
                    return self.send_error(400)
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Cache-Control", "no-cache")
                self.end_headers()
                try:
                    while True:
                        for event in log.events(cursor):
                            cursor = event["id"]
                            self.wfile.write(
                                f"id: {cursor}\ndata: {json.dumps(event)}\n\n".encode()
                            )
                        self.wfile.write(b": heartbeat\n\n")
                        self.wfile.flush()
                        time.sleep(0.6)
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                    pass
            else:
                self.send_error(404)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    print("Lab at http://127.0.0.1:" + str(server.server_port), flush=True)
    server.serve_forever()
