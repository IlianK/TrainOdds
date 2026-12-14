"""Downloads the months that are missing and gets them ready."""

import hashlib
import json
import re
from pathlib import Path
from urllib.request import urlopen

from .prepare import prepare_month, write_stations

PUBLISHED = "https://huggingface.co"
LIST = "/api/datasets/piebro/deutsche-bahn-data/tree/main/monthly_processed_data"
FILE = "/datasets/piebro/deutsche-bahn-data/resolve/main/monthly_processed_data/data-{month}.parquet"
ALL_STATIONS = "2025-11"  # earlier months only have the largest stations
AT_FIRST = 12             # months, when there is no data yet
CHUNK = 1 << 20


def published(server: str = PUBLISHED) -> dict[str, dict]:
    """Every published month with its size and checksum."""
    with urlopen(server + LIST, timeout=30) as reply:
        files = json.load(reply)
    found = {}
    for file in files:
        name = re.fullmatch(r".*/data-(\d{4}-\d{2})\.parquet", file["path"])
        if name and name[1] >= ALL_STATIONS:
            found[name[1]] = {"size": file["size"], "sha256": file["lfs"]["oid"]}
    return dict(sorted(found.items()))


def missing(months: list[str], have: list[str]) -> list[str]:
    """Gaps and newer months, but nothing older than what is already there."""
    return [m for m in months if m not in have and m > min(have)] if have else months[-AT_FIRST:]


def download(month: str, expected: dict, target: Path, server: str = PUBLISHED) -> None:
    unfinished = target.with_suffix(".part")
    check, done = hashlib.sha256(), 0
    try:
        with urlopen(server + FILE.format(month=month), timeout=60) as reply, unfinished.open("wb") as file:
            while chunk := reply.read(CHUNK):
                file.write(chunk)
                check.update(chunk)
                done += len(chunk)
                print(f"\r{month}: {done / 1e6:.0f} of {expected['size'] / 1e6:.0f} MB", end="", flush=True)
        print()
        if check.hexdigest() != expected["sha256"]:
            raise SystemExit(f"{month}: the download is damaged. Please try again.")
        unfinished.replace(target)
    finally:
        unfinished.unlink(missing_ok=True)


def update(data: Path, sure: bool = False, server: str = PUBLISHED) -> list[str]:
    """Asks first, then downloads one month after the other. Returns the new months."""
    stops = data / "stops"
    try:
        available = published(server)
        new = missing(list(available), [p.stem for p in stops.glob("*.parquet")])
        if not new:
            print("You already have all published months.")
            return []
        size = sum(available[m]["size"] for m in new) / 1e6
        print(f"New: {', '.join(new)} ({size:,.0f} MB to download)")
        if not sure and input("Download now? [Y/n] ").strip().lower() not in ("", "y", "yes"):
            return []
        data.mkdir(parents=True, exist_ok=True)
        for month in new:
            # A file that was downloaded by hand is used and kept
            source = data / f"data-{month}.parquet"
            own = source.exists()
            if not own:
                download(month, available[month], source, server)
            print(f"{month}: {prepare_month(source, stops / f'{month}.parquet'):,} stops", flush=True)
            write_stations(stops, [source], data / "stations.parquet")
            if not own:
                source.unlink()
    except OSError as error:
        raise SystemExit(f"That didn't work: {error}. Months that were finished are kept.") from None
    return new
