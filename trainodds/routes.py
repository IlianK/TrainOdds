"""Finds out where to change trains, from the timetable of the last week in the data."""

from datetime import timedelta
from pathlib import Path

from .legs import connect
from .replay import CHANGE_COST

DAYS = 7            # this much of the timetable is searched
ROUTES = 5          # more than that would only add rare ones
OFTEN = 0.4         # a route has to be the best one on this share of the days, at least for one train
LONGEST = "14 hours"

# Filled step by step: `reach` says how late you can leave to be ready at a station at a certain
# time, `onward` how early you arrive if you leave there at a certain time.
SEARCH = f"""
    CREATE TEMP TABLE recent AS
        SELECT station, trip, arr_plan, dep_plan FROM read_parquet($file)
        WHERE NOT unplanned AND coalesce(dep_plan, arr_plan) >= $since AND (NOT $regional_only OR kind <> 'long');
    CREATE TEMP TABLE first AS
        SELECT trip, min(dep_plan) AS dep FROM recent
        WHERE list_contains($start, station) AND list_contains($weekdays, isodow(dep_plan) - 1) GROUP BY trip;
    CREATE TEMP TABLE last AS
        SELECT trip, min(arr_plan) AS arr FROM recent WHERE list_contains($goal, station) AND arr_plan IS NOT NULL GROUP BY trip;
    CREATE TEMP TABLE reach AS
        SELECT station, arr_plan + to_minutes($change) AS ready, max(dep) OVER (PARTITION BY station ORDER BY arr_plan) AS dep
        FROM recent JOIN first USING (trip) WHERE arr_plan > dep AND NOT list_contains($start || $goal, station);
    CREATE TEMP TABLE onward AS
        SELECT station, dep_plan AS leaves, min(arr) OVER (PARTITION BY station ORDER BY dep_plan DESC) AS arr
        FROM recent JOIN last USING (trip) WHERE dep_plan < arr AND NOT list_contains($start || $goal, station);
    CREATE TEMP TABLE found AS
        SELECT dep, arr, [] :: VARCHAR[] AS via FROM first JOIN last USING (trip) WHERE arr > dep
        UNION ALL
        SELECT r.dep, o.arr, [o.station] FROM onward o ASOF JOIN reach r ON r.station = o.station AND r.ready <= o.leaves;
    INSERT INTO found
        WITH enter AS (
            SELECT s.trip, s.station, s.dep_plan AS leaves, r.dep
            FROM recent s ASOF JOIN reach r ON r.station = s.station AND r.ready <= s.dep_plan),
        leave AS (
            SELECT s.trip, s.station, s.arr_plan AS there, o.arr
            FROM (SELECT *, arr_plan + to_minutes($change) AS ready FROM recent WHERE arr_plan IS NOT NULL) s
            ASOF JOIN onward o ON o.station = s.station AND s.ready <= o.leaves)
        SELECT e.dep, l.arr, [e.station, l.station] FROM enter e JOIN leave l USING (trip)
        WHERE e.leaves < l.there AND e.station <> l.station AND l.arr < e.dep + INTERVAL '{LONGEST}';
"""
# Only connections that no later departure beats
BEST = f"""
    WITH rated AS (SELECT *, arr + to_minutes({CHANGE_COST} * len(via)) AS worth FROM found WHERE arr < dep + INTERVAL '{LONGEST}'),
    each AS (SELECT dep, min(worth) AS worth FROM rated GROUP BY dep),
    ranked AS (SELECT *, min(worth) OVER (ORDER BY dep DESC ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING) AS later FROM each)
    SELECT DISTINCT dep, via FROM rated JOIN ranked USING (dep, worth) WHERE later IS NULL OR worth < later
"""


def find_routes(folder: Path, start: tuple, goal: tuple, change: int, regional_only: bool, weekdays: tuple, threads: int | None = None) -> list[tuple]:
    """The stations to change at, one tuple per route. The most useful route comes first."""
    file = str(max((folder / "stops").glob("*.parquet")))
    with connect(threads) as db:
        end, = db.execute("SELECT max(dep_plan) FROM read_parquet($1)", [file]).fetchone()
        values = {"file": file, "since": end.replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=DAYS - 1), "start": list(start),
                  "goal": list(goal), "change": change, "regional_only": regional_only, "weekdays": list(weekdays)}
        for step in SEARCH.split(";")[:-1]:
            db.execute(step, {name: value for name, value in values.items() if f"${name}" in step})
        best = db.execute(BEST).fetchall()
    uses = {}
    for dep, via in best:
        uses.setdefault(tuple(via), set()).add(dep)
    open_, days, routes = {dep for dep, _ in best}, len({dep.date() for dep, _ in best}), []
    while uses and len(routes) < ROUTES:
        via = max(uses, key=lambda v: (len(uses[v] & open_), -len(v), v))
        if len(uses[via] & open_) < OFTEN * days:
            break
        open_ -= uses.pop(via)
        if via:
            routes.append(via)
    return routes
