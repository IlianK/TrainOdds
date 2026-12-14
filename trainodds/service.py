"""Answers one question from the page: which of these trains should I take?"""

from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import date
from functools import lru_cache
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from scipy.stats import chi2_contingency, fisher_exact

from . import model as estimates
from .legs import Trains
from .replay import MINUTE, RECENT_DAYS, VERY_LATE, Board, Day, Wish, clock, days_in, hours_to_search, outcome, regular_trains, replay, timetable, whole_day
from .routes import find_routes

OUTCOMES = ("ok", "late", "very")
CHANCE = 0.05      # differences that would happen by chance more often than this don't count
FEW_DAYS = 30
LATELY = 60        # days


class Problem(ValueError):
    """Something in the question doesn't work; the message is shown on the page."""


def hours(total: int) -> str:
    return "%02d:%02d" % divmod(total % 1440, 60)


class Service:
    def __init__(self, folder: Path, threads: int | None = None):
        self.folder = folder
        self.trains = Trains(folder, threads)
        self.routes = lru_cache(maxsize=256)(lambda *question: find_routes(folder, *question, threads))
        self.stations = self.trains.stations()
        self.known = set(self.stations.station)
        self.eva = dict(zip(self.stations.station, self.stations.eva)) if "eva" in self.stations else {}
        try:
            self.model = joblib.load(folder / "model.joblib")
        except Exception:  # missing, or written by another version of scikit-learn
            self.model = None

    def search(self, text: str, limit: int = 8) -> list[str]:
        words = text.lower().split()
        names = self.stations.station.str.lower()
        # Berlin and a few others are written out, but most people type "Hbf"
        names += names.str.contains("hauptbahnhof").map({True: " hbf", False: ""}) + names.str.contains("hbf").map({True: " hauptbahnhof", False: ""})
        fits = pd.Series(True, index=names.index)
        for word in words:
            fits &= names.str.contains(word, regex=False)
        found = self.stations[fits]
        starts = found.station.str.lower().str.startswith(" ".join(words))
        return pd.concat([found[starts], found[~starts]]).station.head(limit).tolist()

    def check(self, start: list[str], goal: list[str], wish: Wish, regional_only: bool, share: float, every: bool = False, direct: bool = True) -> dict:
        self._validate(start, goal, wish, share)
        ways = self.ways(start, goal, wish, regional_only, direct)
        if not ways:
            places = f"from {' / '.join(start)} to {' / '.join(goal)}"
            raise Problem(f"No direct trains {places} in the data. Try it with changes." if direct else f"No connection {places} with up to two changes in the data.")
        days = sorted({day for _, boards in ways for day in days_in(boards[0].legs, wish.weekdays)})
        if not days:
            raise Problem("No trains on the days you picked.")
        options = self.options(ways, wish, days, share, every)
        if not options:
            raise Problem("No regular trains at that time. Try another time.")
        return {"options": options, "advice": None if every else advice(options, share, wish), "every": every, "goal": share,
                "months": self.trains.months, "numbers": {s: self.eva[s] for s in start + goal if s in self.eva}, "leaving": wish.leaving or every, "tolerance": wish.tolerance}

    def ways(self, start, goal, wish, regional_only, direct) -> list[tuple]:
        """Every way to get there, as the places on it and the trains between them."""
        question = tuple(sorted(start)), tuple(sorted(goal)), wish.change, regional_only, tuple(wish.weekdays)
        routes = [[start, goal]] + ([] if direct else [[start, *([station] for station in via), goal] for via in self.routes(*question)])
        pairs = [pair for route in routes for pair in zip(route, route[1:])]
        with ThreadPoolExecutor(4) as pool:
            boards = iter(list(pool.map(lambda pair: Board(self.trains.legs(*pair, regional_only)), pairs)))
        ways = [(route, [next(boards) for _ in route[1:]]) for route in routes]
        return [(route, boards) for route, boards in ways if all(len(b.legs) for b in boards)]

    def options(self, ways, wish, days, share, every=False) -> list[dict]:
        """The trains that fit the wish, or every train of the day compared with its own timetable."""
        def regular(start, end):
            return [{**o, "way": i} for i, (_, boards) in enumerate(ways) for o in regular_trains(boards, wish, days, start, end)]

        trains = timetable(regular(*hours_to_search(wish)), wish)
        if every:
            trains = whole_day(regular(0, 1440), trains)
        own = replace(wish, leaving=True) if every else wish
        found = []
        for option in trains:
            route, boards = ways[option["way"]]
            result = replay(boards, option, own, days)
            if result:
                found.append({**self._describe(option, result, boards, route, own, share), "journey": journey(boards, result, option, wish),
                              "fits": option.get("fits", True), "slower": option.get("slower", False)})
        return found

    def _validate(self, start, goal, wish, share) -> None:
        if not start or not goal:
            raise Problem("Please choose where you start and where you want to go.")
        unknown = [s for s in start + goal if s not in self.known]
        if unknown:
            raise Problem(f"I don't know the station {unknown[0]}.")
        if set(start) & set(goal):
            raise Problem("Start and destination have to be different stations.")
        if not wish.weekdays:
            raise Problem("Please pick at least one day of the week.")
        if not (0 <= wish.by < 1440 and 0 <= wish.tolerance <= 120 and 0 <= wish.change <= 60 and 0 < share < 1):
            raise Problem("One of the numbers doesn't make sense.")

    def _expected(self, option, boards, route, wish, days) -> float | None:
        """What the model thinks of a train like this, averaged over the weekdays."""
        if self.model is None or len(boards) > 1:
            return None
        legs = boards[0].legs
        kind = legs.kind[legs.train == option["train"]]
        spare = 0 if wish.leaving else wish.by - option["leaves"] - option["takes"]
        monday = pd.Timestamp("2026-01-05")
        rows = pd.DataFrame([{"train": option["train"], "kind": kind.iloc[0], "start": route[0][0], "goal": route[1][0],
                              "dep": monday + pd.Timedelta(days=d, minutes=option["leaves"] % 1440),
                              "ride": option["takes"], "buffer": spare + wish.tolerance} for d in wish.weekdays])
        return float(self.model.expect(rows).mean())

    def _describe(self, option, days: list[Day], boards, route, wish, goal) -> dict:
        codes = [outcome(d, wish.tolerance) for d in days]
        counts = Counter(codes)
        expected = self._expected(option, boards, route, wish, days)
        prior, strength = (0.5, 2.0) if expected is None else (expected, self.model.strength)
        low, high = estimates.likely_range(counts["ok"], len(days), prior, strength)
        delays = pd.Series([d.delay for d in days])
        bad = [d for d, c in zip(days, codes) if c != "ok"]
        due = option["leaves"] + option["takes"]
        sure = due + delay_on(delays, goal)
        return {
            "leaves": hours(option["leaves"]), "arrives": hours(option["leaves"] + option["takes"]),
            "minute": option["leaves"], "due": due, "sure": sure, "sure_by": hours(sure),
            "trains": option["trains"], "days": len(days), "few": len(days) < FEW_DAYS,
            "counts": {o: counts[o] for o in OUTCOMES},
            "estimate": estimates.combine(counts["ok"], len(days), prior, strength), "low": low, "high": high, "model": expected,
            "cancelled": sum(d.cancelled for d in days), "missed": sum(d.missed for d in days),
            "typical": int(delays.median()), "one_in_ten": int(delays.quantile(0.9)),
            "when_bad": int(pd.Series([d.late for d in bad]).median()) if bad else None,
            "reasons": {"cancelled": sum(d.cancelled for d in bad), "missed": sum(d.missed and not d.cancelled for d in bad),
                        "delay": sum(not d.cancelled and not d.missed for d in bad)},
            "weekdays": grouped(days, codes, lambda d: date.fromisoformat(d.date).weekday()),
            "months": grouped(days, codes, lambda d: d.date[:7]),
            "yesterday": after_bad_day(days, codes), "lately": lately(days, codes),
            "log": [{"date": d.date, "late": d.late, "delay": d.delay, "result": c, "cancelled": d.cancelled, "missed": d.missed,
                     "ride": d.ride} for d, c in zip(days, codes)],
        }


def journey(boards: list[Board], days: list[Day], option: dict, wish: Wish) -> dict:
    """The usual timetable of every train on the way, how punctual each one is, and how often each change works."""
    plans = np.array([d.plan for d in days])

    def timetable_of(day):
        return tuple((b.train[k], b.start[k], clock(b.dep[k]), b.goal[k], clock(b.arr[k])) for b, k in zip(boards, day))

    newest = np.datetime64(days[-1].date) - np.timedelta64(RECENT_DAYS, "D")
    recent = [timetable_of(d.plan) for d in days if np.datetime64(d.date) > newest]
    ends = hours(option["leaves"]), hours(option["leaves"] + option["takes"])
    usual, = Counter([t for t in recent if (t[0][2], t[-1][4]) == ends] or recent).most_common(1)
    legs, changes = [], []
    for i, (board, (train, start, dep, goal, arr)) in enumerate(zip(boards, usual[0])):
        k = plans[:, i]
        runs, late = board.runs[k], (board.arr_real[k] - board.arr[k]) / MINUTE
        ok = runs & (late <= wish.tolerance)
        little = runs & ~ok & (late <= wish.tolerance + VERY_LATE)
        legs.append({"train": train, "start": start, "dep": dep, "goal": goal, "arr": arr, "cancelled": int((~runs).sum()),
                     "typical": int(np.median(late[runs])) if runs.any() else None,
                     "counts": {"ok": int(ok.sum()), "late": int(little.sum()), "very": int((~ok & ~little).sum())}})
        if i:
            before, last = boards[i - 1], plans[:, i - 1]
            ready = before.runs[last] & (~runs | (before.arr_real[last] + wish.change * MINUTE <= board.dep_real[k]))
            changes.append({"works": int((ready & runs).sum()), "too_late": int((~ready).sum()), "cancelled": int((ready & ~runs).sum())})
    return {"legs": legs, "changes": changes}


def delay_on(delays, share: float) -> int:
    """The delay that was not exceeded on this share of the days."""
    return int(pd.Series(delays).quantile(share, interpolation="higher"))


def grouped(days, codes, key) -> dict:
    """Outcomes per weekday or month, and whether the differences are more than chance."""
    table = {}
    for day, code in zip(days, codes):
        table.setdefault(key(day), Counter())[code] += 1
    sums = [[row["ok"], row["late"] + row["very"]] for row in table.values()]
    real = len(sums) > 1 and all(map(any, zip(*sums))) and chi2_contingency(sums)[1] < CHANCE
    return {"rows": [{"key": k, **{o: table[k][o] for o in OUTCOMES}} for k in sorted(table)], "real": bool(real)}


def lately(days, codes) -> dict | None:
    """Did the train get better or worse? Compares the last weeks with everything before."""
    start = pd.Timestamp(days[-1].date) - pd.Timedelta(days=LATELY)
    recent = [c == "ok" for d, c in zip(days, codes) if pd.Timestamp(d.date) > start]
    before = [c == "ok" for d, c in zip(days, codes) if pd.Timestamp(d.date) <= start]
    if len(recent) < 10 or len(before) < 10:
        return None
    cells = [[sum(part), len(part) - sum(part)] for part in (recent, before)]
    return {"recent": sum(recent) / len(recent), "before": sum(before) / len(before), "days": LATELY,
            "real": bool(fisher_exact(cells)[1] < CHANCE)}


def after_bad_day(days, codes) -> dict:
    """Is a train more likely to fail if it already failed on the day before?"""
    pairs = [(a != "ok", b != "ok") for (d, a), (e, b) in zip(zip(days, codes), zip(days[1:], codes[1:]))
             if pd.Timestamp(e.date) - pd.Timestamp(d.date) <= pd.Timedelta(days=3)]
    cells = [[sum(p == (x, y) for p in pairs) for y in (True, False)] for x in (True, False)]
    bad_days, good_days = sum(cells[0]), sum(cells[1])
    return {"bad_days": bad_days, "after_bad": cells[0][0] / bad_days if bad_days else None,
            "after_good": cells[1][0] / good_days if good_days else None,
            "real": bool(bad_days and good_days and fisher_exact(cells)[1] < CHANCE)}


def advice(options: list[dict], goal: float, wish: Wish) -> dict:
    """To work: the latest train that is reliable enough. Home: the one that is safely there first."""
    if wish.leaving:
        known = [i for i, o in enumerate(options) if not o["few"]] or range(len(options))
        return {"take": min(known, key=lambda i: (options[i]["sure"], options[i]["due"])), "reached": True, "later": None}
    enough = [i for i, o in enumerate(options) if o["estimate"] >= goal]
    best = max(range(len(options)), key=lambda i: (options[i]["estimate"], options[i]["minute"]))
    take = enough[-1] if enough else best
    later = take + 1 if take + 1 < len(options) else None
    return {"take": take, "reached": bool(enough), "later": later,
            "minutes_a_week": None if later is None else (options[later]["minute"] - options[take]["minute"]) * len(wish.weekdays)}
