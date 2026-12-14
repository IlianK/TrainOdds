"""A small web server for your own computer only."""

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from .replay import Wish
from .service import Problem, Service

WEB = Path(__file__).parent / "web"
PAGES = {"/": ("index.html", "text/html"), "/style.css": ("style.css", "text/css"), "/app.js": ("app.js", "text/javascript")}


def read_question(query: dict) -> dict:
    def one(name, default):
        return query.get(name, [default])[0]

    try:
        start, goal = ([s for s in query.get(name, []) if s] for name in ("from", "to"))
        hour, minute = one("by", "08:30").split(":")
        if not (0 <= int(hour) < 24 and 0 <= int(minute) < 60):
            raise ValueError
        wish = Wish(by=int(hour) * 60 + int(minute), tolerance=int(one("tolerance", 5)),
                    change=int(one("change", 5)), leaving=one("mode", "arrive") == "leave",
                    weekdays=tuple(sorted({int(d) for d in one("days", "01234") if d in "0123456"})))
        return {"start": start, "goal": goal, "wish": wish, "regional_only": one("trains", "all") == "regional",
                "share": float(one("goal", 0.95)), "every": one("every", "") == "yes", "direct": one("changes", "yes") == "no"}
    except ValueError:
        raise Problem("One of the numbers doesn't make sense.") from None


def make_handler(service: Service, demo: bool):
    # Read once, so that the page always belongs to the running program
    pages = {address: ((WEB / name).read_bytes(), kind) for address, (name, kind) in PAGES.items()}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            address = urlsplit(self.path)
            query = parse_qs(address.query, keep_blank_values=True)
            try:
                if address.path in pages:
                    self.reply(200, *pages[address.path])
                elif address.path == "/api/about":
                    self.reply_json({"demo": demo, "months": service.trains.months, "report": read_json(service.folder / "report.json"),
                                     "backtest": read_json(service.folder / "backtest.json"),
                                     "stations": len(service.stations), "model": service.model is not None})
                elif address.path == "/api/stations":
                    self.reply_json(service.search(query.get("q", [""])[0]))
                elif address.path == "/api/check":
                    self.reply_json(service.check(**read_question(query)))
                else:
                    self.reply_json({"problem": "There is no such page."}, 404)
            except Problem as problem:
                self.reply_json({"problem": str(problem)}, 400)
            except BrokenPipeError:
                pass

        def reply_json(self, content, status=200):
            self.reply(status, json.dumps(content).encode(), "application/json")

        def reply(self, status, body, kind):
            self.send_response(status)
            self.send_header("Content-Type", f"{kind}; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):  # your routes don't belong in a log
            pass

    return Handler


def read_json(path: Path):
    return json.loads(path.read_text()) if path.exists() else None


def serve(folder: Path, port: int, demo: bool) -> ThreadingHTTPServer:
    return ThreadingHTTPServer(("127.0.0.1", port), make_handler(Service(folder), demo))
