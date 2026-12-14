"""All trains that went from one place to another, one row per trip."""

from functools import lru_cache
from pathlib import Path

import duckdb
import pandas as pd

LONGEST_RIDE = "12 hours"
TOO_EARLY = pd.Timedelta(minutes=30)  # no train is this early, so the report must be wrong

# A place can be several stations, such as Köln Hbf and Köln Messe/Deutz. A train that is
# moved from one to the other at short notice still counts as running.
LEGS = f"""
    WITH a AS (
        SELECT trip, any_value(train) AS train, any_value(kind) AS kind,
               min(dep_plan) AS dep, arg_min(station, dep_plan) AS start,
               arg_min(dep_real, dep_plan) FILTER (NOT dep_cancelled) AS dep_real,
               bool_and(unplanned) AS unplanned
        FROM stops WHERE list_contains($start, station) AND dep_plan IS NOT NULL GROUP BY trip),
    b AS (
        SELECT trip, min(arr_plan) AS arr, arg_min(station, arr_plan) AS goal,
               min(arr_real) FILTER (NOT arr_cancelled) AS arr_real,
               bool_and(unplanned) AS unplanned
        FROM stops WHERE list_contains($goal, station) AND arr_plan IS NOT NULL GROUP BY trip)
    SELECT train, kind, start, goal, dep, arr, dep_real, arr_real,
           dep_real IS NULL OR arr_real IS NULL AS cancelled,
           NOT (a.unplanned OR b.unplanned) AS planned
    FROM a JOIN b USING (trip)
    WHERE arr > dep AND arr < dep + INTERVAL '{LONGEST_RIDE}'
    ORDER BY dep, arr, train
"""


def connect(threads: int | None = None) -> duckdb.DuckDBPyConnection:
    db = duckdb.connect(config={"threads": threads} if threads else {})
    db.execute("SET enable_progress_bar = false")  # it would end up in the terminal
    return db


class Trains:
    def __init__(self, folder: Path, threads: int | None = None):
        self.folder = folder
        self.threads = threads
        if not list((folder / "stops").glob("*.parquet")):
            raise FileNotFoundError(f"No prepared data in {folder}")
        self._legs = lru_cache(maxsize=32)(self._read)

    @property
    def months(self) -> list[str]:
        return sorted(p.stem for p in (self.folder / "stops").glob("*.parquet"))

    def stations(self) -> pd.DataFrame:
        with duckdb.connect() as db:
            return db.execute("SELECT * FROM read_parquet($1) ORDER BY trains DESC",
                              [str(self.folder / "stations.parquet")]).df()

    def legs(self, start: list[str], goal: list[str], regional_only: bool = False) -> pd.DataFrame:
        found = self._legs(tuple(sorted(start)), tuple(sorted(goal)))
        return found[found.kind != "long"].reset_index(drop=True) if regional_only else found

    def _read(self, start: tuple, goal: tuple) -> pd.DataFrame:
        with connect(self.threads) as db:
            files = str(self.folder / "stops" / "*.parquet").replace("'", "''")
            db.execute(f"CREATE VIEW stops AS FROM read_parquet('{files}')")
            # Reading by station is fast because the files are sorted by it
            legs = db.execute(LEGS, {"start": list(start), "goal": list(goal)}).df()
        for column in ("dep", "arr", "dep_real", "arr_real"):
            legs[column] = legs[column].astype("datetime64[s]")
        return repair(legs)


def repair(legs: pd.DataFrame) -> pd.DataFrame:
    """A train can't be hours early, and it can't arrive before it left."""
    legs = legs.copy()
    for real, plan in (("dep_real", "dep"), ("arr_real", "arr")):
        legs[real] = legs[real].mask(legs[real] < legs[plan] - TOO_EARLY, legs[plan])
    wrong = legs.arr_real < legs.dep_real
    legs.loc[wrong, "arr_real"] = legs.arr[wrong] + (legs.dep_real[wrong] - legs.dep[wrong])
    return legs
