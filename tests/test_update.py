import contextlib
import hashlib
import io
import json
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from trainodds.update import FILE, LIST, missing, published, update

from .test_prepare import ROWS, make_month


class UpdateTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.data = Path(temp.name) / "data"
        source = Path(temp.name) / "source.parquet"
        make_month(source, ROWS)
        self.content = source.read_bytes()
        self.files = {m: self.content for m in ("2025-10", "2025-11", "2025-12", "2026-01")}
        self.checksum = hashlib.sha256(self.content).hexdigest()
        self.asked = []
        test = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                test.asked.append(self.path)
                if self.path == LIST:
                    body = json.dumps([{"path": f"monthly_processed_data/data-{m}.parquet", "size": len(c), "lfs": {"oid": test.checksum}}
                                       for m, c in test.files.items()] + [{"path": "monthly_processed_data/README.md", "size": 1}]).encode()
                else:
                    body = next((c for m, c in test.files.items() if self.path == FILE.format(month=m)), None)
                self.send_response(404 if body is None else 200)
                self.end_headers()
                self.wfile.write(body or b"")

            def log_message(self, *args):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.server = f"http://127.0.0.1:{server.server_port}"

    def update(self, **more):
        with contextlib.redirect_stdout(io.StringIO()):
            return update(self.data, server=self.server, **{"sure": True, **more})

    def months(self):
        return sorted(p.stem for p in (self.data / "stops").glob("*.parquet"))

    def test_which_months_are_missing(self):
        months = [f"2026-{m:02}" for m in range(1, 13)] + ["2027-01"]
        self.assertEqual(missing(months, []), months[1:])
        self.assertEqual(missing(months, ["2026-10", "2026-12"]), ["2026-11", "2027-01"])
        self.assertEqual(missing(months, months), [])

    def test_only_months_with_all_stations(self):
        self.assertEqual(list(published(self.server)), ["2025-11", "2025-12", "2026-01"])

    def test_from_nothing_and_then_only_the_new_one(self):
        self.assertEqual(self.update(), ["2025-11", "2025-12", "2026-01"])
        self.assertEqual(self.months(), ["2025-11", "2025-12", "2026-01"])
        self.assertEqual(sorted(p.name for p in self.data.iterdir()), ["stations.parquet", "stops"])
        self.assertEqual(self.update(), [])
        self.files["2026-02"] = self.content
        self.asked.clear()
        self.assertEqual(self.update(), ["2026-02"])
        self.assertEqual(len(self.asked), 2)

    def test_own_downloads_are_used_and_kept(self):
        self.data.mkdir()
        mine = self.data / "data-2025-12.parquet"
        mine.write_bytes(self.content)
        self.update()
        self.assertTrue(mine.exists())
        self.assertNotIn(FILE.format(month="2025-12"), self.asked)

    def test_asks_first(self):
        for answer, expected in (("n", []), ("", ["2025-11", "2025-12", "2026-01"])):
            with patch("builtins.input", return_value=answer):
                self.assertEqual(self.update(sure=False), expected)

    def test_damaged_download(self):
        self.files["2025-12"] = self.content[:-100]
        with self.assertRaises(SystemExit):
            self.update()
        self.assertEqual(self.months(), ["2025-11"])
        self.assertEqual([p.name for p in self.data.glob("data-*")], [])

    def test_no_connection(self):
        self.server = "http://127.0.0.1:9"
        with self.assertRaises(SystemExit):
            self.update()


if __name__ == "__main__":
    unittest.main()
