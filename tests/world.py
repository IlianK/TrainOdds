"""Builds small invented timetables."""

import atexit
import shutil
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

import duckdb
import pandas as pd

COLUMNS = ["station", "trip", "kind", "train", "arr_plan", "arr_real", "dep_plan", "dep_real", "arr_cancelled", "dep_cancelled", "unplanned"]


class World:
    def __init__(self, start="2026-06-01", days=56):  # a Monday
        self.days = [datetime.fromisoformat(start) + timedelta(days=i) for i in range(days)]
        self.rows, self.trips = [], 0

    def run(self, day: datetime, train: str, stops: list, delay=0, cancelled=False, kind="regional", arr_delay=None, unplanned=False):
        """`stops` are (station, "HH:MM"); hours above 23 are after midnight."""
        self.trips += 1
        for i, (station, time) in enumerate(stops):
            hour, minute = map(int, time.split(":"))
            plan = day + timedelta(hours=hour, minutes=minute)
            late = timedelta(minutes=delay if i == 0 or arr_delay is None else arr_delay)
            first, last = i == 0, i == len(stops) - 1
            self.rows.append([station, self.trips, kind, train, None if first else plan, None if first else plan + late,
                              None if last else plan, None if last else plan + late, cancelled and not first, cancelled and not last, unplanned])

    def daily(self, train, stops, delays=None, cancelled=(), weekdays=range(7), **more):
        """The same train every day. `delays` gives minutes for single days."""
        for i, day in enumerate(self.days):
            if day.weekday() in weekdays:
                self.run(day, train, stops, delay=(delays or {}).get(i, 0), cancelled=i in cancelled, **more)

    def save(self, monthly=False) -> Path:
        folder = Path(tempfile.mkdtemp())
        atexit.register(shutil.rmtree, folder)
        (folder / "stops").mkdir()
        frame = pd.DataFrame(self.rows, columns=COLUMNS)
        for column in COLUMNS[4:8]:
            frame[column] = pd.to_datetime(frame[column]).astype("datetime64[us]")
        with duckdb.connect() as db:
            db.register("frame", frame)
            month = "strftime(coalesce(dep_plan, arr_plan), '%Y-%m')" if monthly else "'2026-06'"
            for name, in db.execute(f"SELECT DISTINCT {month} FROM frame").fetchall():
                db.execute(f"COPY (SELECT * FROM frame WHERE {month} = '{name}' ORDER BY station) TO '{folder}/stops/{name}.parquet' (FORMAT parquet)")
            db.execute(f"COPY (SELECT station, count(*) AS trains FROM frame GROUP BY station) TO '{folder}/stations.parquet' (FORMAT parquet)")
        return folder
