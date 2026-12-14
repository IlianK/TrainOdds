"""Does the advice come true? Gives it with older data only and looks at the months after."""

import json
import os
import random
from multiprocessing import get_context
from pathlib import Path

import duckdb
import pandas as pd

from .model import TEST_MONTHS
from .replay import Board, Wish, days_in, outcome, replay
from .service import Service, advice, delay_on

GOALS = (0.8, 0.9, 0.95, 0.98)
ROUTES = 2000
ENOUGH = (60, 10)    # days before and after, so that a route counts
BINS = (0, 0.5, 0.7, 0.8, 0.9, 0.95, 1)
service = None


def random_questions(stops: Path, month: str, count: int) -> list[tuple]:
    """Pairs of stations with a direct train, with a random time between 6 and 22."""
    with duckdb.connect() as db:
        pairs = db.execute(f"""
            WITH picked AS (SELECT trip, station, dep_plan, arr_plan FROM read_parquet('{stops}/{month}.parquet')
                          WHERE kind <> 'bus' AND NOT unplanned AND hash(trip) % 5 = 0)
            SELECT DISTINCT a.station, b.station FROM picked a JOIN picked b USING (trip)
            WHERE b.arr_plan BETWEEN a.dep_plan + INTERVAL 10 MINUTE AND a.dep_plan + INTERVAL 2 HOUR ORDER BY ALL""").fetchall()
    chance = random.Random(1)
    return [(a, b, chance.randrange(360, 1320, 5)) for a, b in chance.sample(pairs, min(count, len(pairs)))]


def start(folder: Path) -> None:
    global service
    service = Service(folder, threads=1)


def ask(question: tuple) -> dict:
    """What the app would have said back then, and what happened afterwards."""
    start_station, goal_station, by = question
    legs = service.trains.legs([start_station], [goal_station])
    first_day = pd.Timestamp(service.trains.months[-TEST_MONTHS])
    old, full = Board(legs[legs.dep < first_day].reset_index(drop=True)), Board(legs)
    found = {"arrive": [], "leave": [], "trains": []}
    for leaving in (False, True):
        wish = Wish(by=by, leaving=leaving)
        before = days_in(old.legs, wish.weekdays)
        after = [d for d in days_in(legs, wish.weekdays) if d >= first_day]
        if len(before) < ENOUGH[0] or len(after) < ENOUGH[1]:
            continue
        options = service.options([([[start_station], [goal_station]], [old])], wish, before, GOALS[0])
        if not options:
            continue
        real = [replay([full], {"train": o["trains"][0], "leaves": o["minute"]}, wish, after) for o in options]
        good = [sum(outcome(d, wish.tolerance) == "ok" for d in days) for days in real]
        if not leaving:
            found["trains"] += [(o["estimate"], g, len(days)) for o, g, days in zip(options, good, real) if len(days) >= ENOUGH[1]]
        for goal in GOALS:
            for o in options:
                o["sure"] = o["due"] + delay_on([d["delay"] for d in o["log"]], goal)
            chosen = advice(options, goal, wish)
            take, days = options[chosen["take"]], real[chosen["take"]]
            if len(days) < ENOUGH[1]:
                continue
            if leaving:
                found["leave"].append((goal, goal, sum(d.delay <= take["sure"] - take["due"] for d in days), len(days)))
            elif chosen["reached"]:
                found["arrive"].append((goal, take["estimate"], good[chosen["take"]], len(days)))
    return found


def summary(rows: list[tuple]) -> list[dict]:
    """Rows of (group, said, good days, days)."""
    frame = pd.DataFrame(rows, columns=["group", "said", "good", "days"])
    frame["said"] *= frame.days
    sums = frame.groupby("group").agg(said=("said", "sum"), good=("good", "sum"), days=("days", "sum"), advice=("days", "size"))
    return [{"goal": float(goal), "said": float(r.said / r.days), "was": float(r.good / r.days), "advice": int(r.advice)} for goal, r in sums.iterrows()]


def backtest(data: Path, routes: int = ROUTES) -> dict:
    months = sorted(p.stem for p in (data / "stops").glob("*.parquet"))
    questions = random_questions(data / "stops", months[-TEST_MONTHS - 1], routes)
    # Several processes with one core each are much faster than one with all of them
    os.environ["OMP_NUM_THREADS"] = "1"
    found = {"arrive": [], "leave": [], "trains": []}
    with get_context("spawn").Pool(max(1, (os.cpu_count() or 2) - 2), start, (data,)) as pool:
        for n, part in enumerate(pool.imap_unordered(ask, questions, chunksize=4), 1):
            for key in found:
                found[key] += part[key]
            if n % 50 == 0 or n == len(questions):
                print(f"\r{n} of {len(questions)} routes", end="", flush=True)
    print()
    groups = pd.cut([said for said, _, _ in found["trains"]], BINS, labels=BINS[1:])
    result = {"tested_on": months[-TEST_MONTHS:], "routes": len(questions), "arrive": summary(found["arrive"]), "leave": summary(found["leave"]),
              "trains": summary([(group, *row) for group, row in zip(groups, found["trains"])])}
    (data / "backtest.json").write_text(json.dumps(result, indent=1))
    return result
