"""Replays past days: if you had aimed for this train, when would you have arrived?"""

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from itertools import pairwise

import numpy as np
import pandas as pd

MINUTE = np.timedelta64(60, "s")
LONGEST_WAIT = 240     # minutes; after that you count as stranded
SAME_TRAIN = 5         # minutes the timetable may differ between two days
RECENT_DAYS = 28       # the timetable on show comes from the last days of the data
VERY_LATE = 15         # minutes
CHANGE_COST = 10       # minutes that one more change has to save
EARLIEST = 150         # minutes before the last train that would be in time


@dataclass
class Wish:
    """What the person wants. Times are minutes since midnight."""
    by: int = 510
    tolerance: int = 5             # acceptable delay in minutes
    weekdays: tuple = (0, 1, 2, 3, 4)
    change: int = 5                # minutes needed to change trains
    leaving: bool = False          # `by` is the earliest departure instead of the latest arrival
    options: int = 10


@dataclass
class Day:
    date: str
    late: int                      # minutes after the time you wanted to be there
    delay: int                     # minutes after the planned arrival
    cancelled: bool                # the train you aimed for
    missed: bool                   # the planned connection
    ride: list = field(default_factory=list)
    plan: list = field(default_factory=list)  # the planned trains, as rows of the boards


class Board:
    """The trains between two places, quick to search by time."""

    def __init__(self, legs: pd.DataFrame):
        self.legs = legs
        self.dep = legs.dep.to_numpy("datetime64[s]")
        self.arr = legs.arr.to_numpy("datetime64[s]")
        self.dep_real = legs.dep_real.to_numpy("datetime64[s]")
        self.arr_real = legs.arr_real.to_numpy("datetime64[s]")
        self.runs = ~legs.cancelled.to_numpy(bool)
        self.planned = legs.planned.to_numpy(bool)
        self.train = legs.train.to_numpy(object)
        self.start, self.goal = legs.start.to_numpy(object), legs.goal.to_numpy(object)

    def window(self, start, end) -> slice:
        return slice(*np.searchsorted(self.dep, [start, end]))

    def board(self, now) -> int | None:
        """The train that promises to arrive first, going by the delays shown at departure."""
        near = self.window(now - LONGEST_WAIT * MINUTE, now + LONGEST_WAIT * MINUTE)
        leaves = self.dep_real[near]
        with np.errstate(invalid="ignore"):
            possible = np.flatnonzero(self.runs[near] & (leaves >= now) & (leaves <= now + LONGEST_WAIT * MINUTE))
        if not len(possible):
            return None
        possible += near.start
        promise = self.arr[possible] + (self.dep_real[possible] - self.dep[possible])
        return int(possible[np.argmin(promise)])

    def connection(self, ready) -> int | None:
        """The planned train with the earliest arrival, by the timetable alone."""
        near = self.window(ready, ready + LONGEST_WAIT * MINUTE)
        possible = np.flatnonzero(self.planned[near]) + near.start
        return int(possible[np.argmin(self.arr[possible])]) if len(possible) else None


def clock(time) -> str:
    return str(time)[11:16]


def minutes(span) -> int:
    return int(span / MINUTE)


def travel(boards: list[Board], aimed: int, change: int, loyal: bool = False):
    """Goes to the platform for the aimed train and takes whatever gets there first.

    Someone loyal waits for the aimed train, unless it is cancelled."""
    first = boards[0]
    now = first.dep[aimed]
    if first.runs[aimed]:
        now = min(now, first.dep_real[aimed])  # a few trains leave early
    taken = []
    for board in boards:
        train = aimed if loyal and board is first and first.runs[aimed] else board.board(now)
        if train is None:
            return None, taken
        taken.append(train)
        now = board.arr_real[train] + change * MINUTE
    return boards[-1].arr_real[taken[-1]], taken


def plan(boards: list[Board], aimed: int, change: int) -> list[int] | None:
    trains = [aimed]
    for before, board in zip(boards, boards[1:]):
        following = board.connection(before.arr[trains[-1]] + change * MINUTE)
        if following is None:
            return None
        trains.append(following)
    return trains


def reached(before: tuple, after: tuple, change: int) -> bool:
    """Whether the planned connection worked. Each side is a board and a train on it."""
    (first, a), (second, b) = before, after
    return bool(first.runs[a] and second.runs[b] and first.arr_real[a] + change * MINUTE <= second.dep_real[b])


def days_in(legs: pd.DataFrame, weekdays) -> list[np.datetime64]:
    days = legs.dep.dt.normalize().drop_duplicates()
    return [d.to_datetime64().astype("datetime64[s]") for d in days if d.day_of_week in weekdays]


def regular_trains(boards: list[Board], wish: Wish, days: list, start: int, end: int) -> list[dict]:
    """Trains that ran on enough of the last days and left between these minutes of the day."""
    first, found = boards[0], {}
    recent = [d for d in days if d > days[-1] - np.timedelta64(RECENT_DAYS, "D")]
    for day in recent:
        near = first.window(day + start * MINUTE, day + end * MINUTE)
        for k in range(near.start, near.stop):
            if not first.planned[k]:
                continue
            trains = plan(boards, k, wish.change)
            if trains is None:
                continue
            arrival = boards[-1].arr[trains[-1]]
            leaves = minutes(first.dep[k] - day)
            times = found.setdefault(first.train[k], {})
            key = next((t for t in times if abs(t - leaves) <= SAME_TRAIN), leaves)
            times.setdefault(key, []).append((leaves, minutes(arrival - first.dep[k]), [b.train[t] for b, t in zip(boards, trains)]))
    options = []
    for train, seen in ((train, seen) for train, times in found.items() for seen in times.values()):
        if len(seen) < 0.2 * len(recent):
            continue
        leaves = pd.Series([s[0] for s in seen]).mode()[0]
        same = [s for s in seen if s[0] == leaves] or seen
        takes = int(pd.Series([s[1] for s in same]).median())
        options.append({"train": train, "leaves": int(leaves), "takes": takes, "trains": same[-1][2], "changes": len(boards) - 1})
    return sorted(options, key=lambda o: (o["leaves"], o["takes"], o["train"]))


def hours_to_search(wish: Wish) -> tuple[int, int]:
    return (wish.by, wish.by + 180) if wish.leaving else (wish.by - 720, wish.by)


def timetable(options: list[dict], wish: Wish) -> list[dict]:
    """The trains that fit the wish, with the latest departure last."""
    start, end = hours_to_search(wish)
    near = [o for o in options if start <= o["leaves"] < end]
    if wish.leaving:
        return without_detours(near)[:wish.options]
    options = without_detours([o for o in near if o["leaves"] + o["takes"] <= wish.by])
    if not options:
        return []
    # Nobody gets up hours earlier than necessary
    near = [o for o in options if o["leaves"] >= options[-1]["leaves"] - EARLIEST]
    return (near if len(near) > 2 else options[-3:])[-wish.options:]


def whole_day(options: list[dict], fitting: list[dict]) -> list[dict]:
    """Every train of the day. "fits" marks those from `timetable`, "slower" direct ones that another train beats."""
    known = {(o["leaves"], o["takes"]) for o in fitting}
    others = {(o["leaves"], o["takes"]): o for o in reversed(options)}
    others = [o for key, o in others.items() if key not in known]
    quick = {(o["leaves"], o["takes"]) for o in without_detours(fitting + others)}
    others = [{**o, "fits": False, "slower": (o["leaves"], o["takes"]) not in quick} for o in others]
    return sorted([{**o, "fits": True, "slower": False} for o in fitting] + [o for o in others if not (o["slower"] and o["changes"])],
                  key=lambda o: (o["leaves"], o["takes"]))


def without_detours(options: list[dict]) -> list[dict]:
    """Drops trains that another one beats by leaving later and arriving earlier."""
    rated = [(o["leaves"], o["leaves"] + o["takes"] + CHANGE_COST * o["changes"], o) for o in options]
    kept = [o for leaves, worth, o in rated
            if not any(later >= leaves and better <= worth and (later, better) != (leaves, worth) for later, better, _ in rated)]
    unique = {(o["leaves"], o["takes"] + CHANGE_COST * o["changes"]): o for o in reversed(kept)}
    return sorted(unique.values(), key=lambda o: o["leaves"])


def same_train(board: Board, option: dict, day) -> int | None:
    """The same train on another day, which may leave a few minutes earlier or later."""
    target = day + option["leaves"] * MINUTE
    near = board.window(target - SAME_TRAIN * MINUTE, target + (SAME_TRAIN + 1) * MINUTE)
    best = None
    for k in range(near.start, near.stop):
        if not board.planned[k]:
            continue
        rank = (board.train[k] != option["train"], abs(minutes(board.dep[k] - target)))
        if best is None or rank < best[0]:
            best = (rank, k)
    return None if best is None else best[1]


def replay(boards: list[Board], option: dict, wish: Wish, days: list) -> list[Day]:
    result = []
    for day in days:
        aimed = same_train(boards[0], option, day)
        trains = None if aimed is None else plan(boards, aimed, wish.change)
        if trains is None:
            continue
        planned = boards[-1].arr[trains[-1]]
        wanted = planned if wish.leaving else day + wish.by * MINUTE
        if not wish.leaving and planned > wanted:
            continue  # on that day the timetable was too different
        arrival, taken = travel(boards, aimed, wish.change, option.get("slower", False))
        stranded = arrival is None or minutes(arrival - planned) > LONGEST_WAIT
        if stranded:
            arrival = planned + LONGEST_WAIT * MINUTE
        missed = not all(reached(*pair, wish.change) for pair in pairwise(zip(boards, trains)))
        ride = [{"train": b.train[t], "dep": clock(b.dep[t]), "dep_real": clock(b.dep_real[t]), "arr": clock(b.arr[t]),
                 "arr_real": clock(b.arr_real[t])} for b, t in zip(boards, taken)]
        result.append(Day(str(day.astype("datetime64[D]")), minutes(arrival - wanted), minutes(arrival - planned),
                          not bool(boards[0].runs[aimed]), missed, [] if stranded else ride, trains))
    return result


def outcome(day: Day, tolerance: int) -> str:
    over = day.late - tolerance
    return "ok" if over <= 0 else "late" if over <= VERY_LATE else "very"
