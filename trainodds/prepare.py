"""Turns the monthly files into smaller ones that are sorted by station."""

from pathlib import Path

import duckdb

LONG_DISTANCE = ("ICE", "IC", "EC", "ECE", "RJ", "RJX", "NJ", "EN", "FLX", "TGV", "EUR", "WB", "D")

# A trip is the stop id without its last number; the ride id alone repeats every day.
# Regional trains go by their line ("RE 5"), long-distance trains by their number ("ICE 826").
STOPS = """
    SELECT coalesce(station_name, xml_station_name) AS station,
           hash(regexp_extract(id, '^(.*-[0-9]{{10}})-[0-9]+$', 1)) AS trip,
           CASE WHEN train_type IN {long} THEN 'long'
                WHEN train_type = 'Bus' OR train_type IS NULL OR line_number IN ('EV', 'SEV') THEN 'bus'
                ELSE 'regional' END AS kind,
           trim(CASE WHEN train_type IN {long} OR line_number IS NULL
                     THEN coalesce(train_type, 'Bus') || ' ' || coalesce(train_number, '')
                WHEN regexp_matches(line_number, '^[A-Za-z]+ ?[0-9]')
                     THEN regexp_replace(line_number, '^([A-Za-z]+) ?([0-9])', '\\1 \\2')
                ELSE coalesce(train_type, 'Bus') || ' ' || line_number END) AS train,
           arrival_planned_time::TIMESTAMP AS arr_plan,
           arrival_change_time::TIMESTAMP AS arr_real,
           departure_planned_time::TIMESTAMP AS dep_plan,
           departure_change_time::TIMESTAMP AS dep_real,
           coalesce(arrival_is_canceled, false) AS arr_cancelled,
           coalesce(departure_is_canceled, false) AS dep_cancelled,
           is_additional_stop OR is_replacement_train OR NOT has_plan_record AS unplanned
    FROM read_parquet('{source}')
    WHERE coalesce(station_name, xml_station_name) IS NOT NULL
"""


def prepare_month(source: Path, target: Path, memory: str = "4GB") -> int:
    """Writes one month and returns the number of stops."""
    target.parent.mkdir(parents=True, exist_ok=True)
    unfinished = target.with_suffix(".tmp")
    with duckdb.connect() as db:
        db.execute(f"SET memory_limit='{memory}'")
        db.execute(f"SET temp_directory='{target.parent / 'tmp'}'")
        query = STOPS.format(source=source, long=LONG_DISTANCE)
        db.execute(f"COPY ({query} ORDER BY station, coalesce(dep_plan, arr_plan)) TO '{unfinished}' "
                   "(FORMAT parquet, COMPRESSION zstd, ROW_GROUP_SIZE 50000)")
        count = db.execute(f"SELECT count(*) FROM read_parquet('{unfinished}')").fetchone()[0]
    unfinished.replace(target)
    return count


def prepare(data: Path) -> None:
    sources = sorted(data.glob("data-*.parquet"))
    if not sources:
        raise SystemExit(f"No files like data-2026-11.parquet in {data}. Get them with: python -m trainodds update")
    stops = data / "stops"
    for source in sources:
        target = stops / source.name.replace("data-", "")
        if target.exists() and target.stat().st_mtime > source.stat().st_mtime:
            print(f"{target.stem}: already prepared")
            continue
        print(f"{target.stem}: {prepare_month(source, target):,} stops", flush=True)
    write_stations(stops, sources, data / "stations.parquet")


def write_stations(stops: Path, sources: list[Path], target: Path) -> None:
    """All stations with their number of trains and their official number, which links to bahn.de need."""
    unfinished = target.with_suffix(".tmp")
    with duckdb.connect() as db:
        db.execute("CREATE TABLE numbers (station VARCHAR, eva BIGINT)")
        if target.exists() and "eva" in db.execute(f"SELECT * FROM read_parquet('{target}') LIMIT 0").df():
            db.execute(f"INSERT INTO numbers SELECT station, eva FROM read_parquet('{target}')")  # from months deleted since
        for source in sources:
            db.execute(f"INSERT INTO numbers SELECT DISTINCT coalesce(station_name, xml_station_name), try_cast(eva AS BIGINT) FROM read_parquet('{source}')")
        # Big stations have several numbers; the lowest one is the station as a whole
        db.execute(f"""COPY (SELECT station, count(*) AS trains, any_value(n.eva) AS eva FROM read_parquet('{stops}/*.parquet') s
                       LEFT JOIN (SELECT station, min(eva) AS eva FROM numbers GROUP BY station) n USING (station)
                       WHERE NOT unplanned GROUP BY station ORDER BY trains DESC) TO '{unfinished}' (FORMAT parquet)""")
    unfinished.replace(target)
