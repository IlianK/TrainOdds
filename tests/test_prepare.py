import tempfile
import unittest
from pathlib import Path

import duckdb

from trainodds.prepare import prepare, prepare_month

ROWS = [  # station, other name, id, type, number, line, extra stop, replacement, has plan
    ("Köln Hbf", "x", "-123-2606010700-1", "RE", "101", "5", False, False, True),
    ("Bonn Hbf", "x", "-123-2606010700-2", "RE", "101", "RE5", False, False, True),
    (None, "Siegburg", "-123-2606020700-1", "ICE", "826", "42", False, False, True),
    ("Bonn Hbf", "x", "77-2606020700-10", "Bus", "9", "SEV", False, False, True),
    ("Bonn Hbf", "x", "78-2606020700-1", "RB", "9", "26", True, False, True),
]


def make_month(path: Path, rows: list) -> None:
    """A file like the published ones."""
    with duckdb.connect() as db:
        db.execute("""CREATE TABLE t (station_name VARCHAR, xml_station_name VARCHAR, id VARCHAR, train_type VARCHAR, train_number VARCHAR,
            line_number VARCHAR, is_additional_stop BOOLEAN, is_replacement_train BOOLEAN, has_plan_record BOOLEAN,
            arrival_planned_time TIMESTAMP, arrival_change_time TIMESTAMP, departure_planned_time TIMESTAMP, departure_change_time TIMESTAMP,
            arrival_is_canceled BOOLEAN, departure_is_canceled BOOLEAN, eva VARCHAR)""")
        for row in rows:
            eva = {"Köln Hbf": "08000207", "Bonn Hbf": "08000044" if row[3] == "RE" else "08073044"}.get(row[0], "08005556")
            db.execute("INSERT INTO t VALUES (?,?,?,?,?,?,?,?,?, NULL, NULL, '2026-06-01 07:00', '2026-06-01 07:03', NULL, false, ?)", [*row, eva])
        db.execute(f"COPY t TO '{path}' (FORMAT parquet)")


class PrepareTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.data = Path(temp.name)
        make_month(self.data / "data-2026-06.parquet", ROWS)

    def rows(self, columns, path="stops/2026-06.parquet"):
        with duckdb.connect() as db:
            return db.execute(f"SELECT {columns} FROM '{self.data / path}'").fetchall()

    def test_names_and_trips(self):
        self.assertEqual(prepare_month(self.data / "data-2026-06.parquet", self.data / "stops/2026-06.parquet"), 5)
        rows = self.rows("station, train, kind, unplanned, trip")
        self.assertEqual(sorted(r[:4] for r in rows), [
            ("Bonn Hbf", "Bus SEV", "bus", False), ("Bonn Hbf", "RB 26", "regional", True), ("Bonn Hbf", "RE 5", "regional", False),
            ("Köln Hbf", "RE 5", "regional", False), ("Siegburg", "ICE 826", "long", False)])
        self.assertEqual(len({r[4] for r in rows}), 4)
        self.assertEqual(len({r[4] for r in rows if r[1] == "RE 5"}), 1)

    def test_runs_only_once(self):
        prepare(self.data)
        target = self.data / "stops/2026-06.parquet"
        before = target.stat().st_mtime_ns
        prepare(self.data)
        self.assertEqual(target.stat().st_mtime_ns, before)
        self.assertEqual(self.rows("station", "stations.parquet")[0], ("Bonn Hbf",))

    def test_station_numbers(self):
        prepare(self.data)
        self.assertEqual(sorted(self.rows("station, eva", "stations.parquet")), [("Bonn Hbf", 8000044), ("Köln Hbf", 8000207), ("Siegburg", 8005556)])
        (self.data / "data-2026-06.parquet").unlink()
        make_month(self.data / "data-2026-07.parquet", [r for r in ROWS if r[0] == "Köln Hbf"])
        prepare(self.data)
        self.assertEqual(dict(self.rows("station, eva", "stations.parquet"))["Bonn Hbf"], 8000044)  # still known

    def test_without_files(self):
        with tempfile.TemporaryDirectory() as empty, self.assertRaises(SystemExit):
            prepare(Path(empty))


if __name__ == "__main__":
    unittest.main()
