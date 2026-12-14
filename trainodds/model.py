"""Estimates how reliable a train is when there are only a few days to go by.

The model has never seen the train itself. It only knows what kind of train it is, when and
where it runs and how much buffer there is. The more days there are, the less it counts.
"""

import json
from dataclasses import dataclass
from pathlib import Path

import duckdb
import joblib
import numpy as np
import pandas as pd
from scipy.stats import beta
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.metrics import brier_score_loss

TYPES = ["S", "RB", "RE", "ICE", "IC"]  # everything else counts as "other"
FEATURES = ["type", "long", "hour", "weekday", "ride", "from_rate", "to_rate", "buffer"]
BUFFERS = [0, 2, 5, 10, 15, 20, 30, 45, 60]
TEST_MONTHS = 2      # the last months are only for testing
TUNE_MONTHS = 1      # the one before them decides how much the model counts
TRIPS = 60_000       # commutes to learn from
HISTORY = [0, 3, 10, 30, 100]
UNSURE = 0.9         # the range on the page covers this share


def features(rows: pd.DataFrame, rates: pd.Series, average: float) -> pd.DataFrame:
    """`rows` needs train, kind, start, goal, dep, ride and buffer."""
    letters = rows.train.str.extract(r"^([A-Za-z]+)")[0]
    return pd.DataFrame({
        "type": letters.map({t: i for i, t in enumerate(TYPES)}).fillna(len(TYPES)).astype(int),
        "long": (rows.kind == "long").astype(int),
        "hour": rows.dep.dt.hour + rows.dep.dt.minute / 60,
        "weekday": rows.dep.dt.day_of_week,
        "ride": rows.ride,
        "from_rate": rows.start.map(rates).fillna(average),
        "to_rate": rows.goal.map(rates).fillna(average),
        "buffer": rows.buffer,
    })[FEATURES]


@dataclass
class Model:
    classifier: HistGradientBoostingClassifier
    rates: pd.Series     # share of punctual stops per station
    average: float
    strength: float      # the model counts as much as this many days

    def expect(self, rows: pd.DataFrame) -> np.ndarray:
        return self.classifier.predict_proba(features(rows, self.rates, self.average))[:, 1]


def combine(good, days, expected, strength):
    """Counting and the model together: the model counts like a few extra days."""
    return (good + strength * expected) / (days + strength)


def likely_range(good: int, days: int, expected: float, strength: float) -> tuple[float, float]:
    a = good + strength * expected
    b = days - good + strength * (1 - expected)
    edge = (1 - UNSURE) / 2
    low, high = beta.ppf([edge, 1 - edge], max(a, 1e-3), max(b, 1e-3))
    return float(low), float(high)


def sample_commutes(stops: Path, memory: str = "4GB") -> pd.DataFrame:
    """Random pairs of stations on random trains, with every weekday that train ran."""
    files = f"read_parquet('{stops}/*.parquet')"
    with duckdb.connect() as db:
        db.execute(f"SET memory_limit='{memory}'")
        db.execute(f"SET temp_directory='{stops / 'tmp'}'")
        total = db.execute(f"SELECT count(DISTINCT trip) FROM {files} WHERE hash(trip) % 100 = 0").fetchone()[0] * 100
        every = max(1, total // TRIPS)
        db.execute(f"""
            CREATE TABLE picked AS
            SELECT trip, station, train, dep_plan, arr_plan, hash(trip, station) AS luck
            FROM {files} WHERE hash(trip, 1) % {every} = 0 AND NOT unplanned AND kind <> 'bus'""")
        db.execute("""
            CREATE TABLE commutes AS
            WITH start AS (SELECT DISTINCT ON (trip) * FROM picked WHERE dep_plan IS NOT NULL ORDER BY trip, luck),
                 goal AS (SELECT DISTINCT ON (p.trip) p.trip, p.station, p.arr_plan FROM picked p JOIN start s USING (trip)
                          WHERE p.arr_plan > s.dep_plan AND p.arr_plan < s.dep_plan + INTERVAL 3 HOUR AND p.station <> s.station
                          ORDER BY p.trip, hash(p.luck, 2))
            SELECT DISTINCT ON (s.station, g.station, s.train, strftime(s.dep_plan, '%H:%M'))
                   row_number() OVER () AS commute, s.station AS start, g.station AS goal, s.train, strftime(s.dep_plan, '%H:%M') AS leaves
            FROM start s JOIN goal g USING (trip)""")
        db.execute(f"""
            CREATE TABLE leaving AS
            SELECT c.commute, s.trip, s.kind, s.dep_plan, s.dep_cancelled
            FROM {files} s JOIN commutes c ON s.station = c.start AND s.train = c.train AND strftime(s.dep_plan, '%H:%M') = c.leaves
            WHERE NOT s.unplanned AND isodow(s.dep_plan) <= 5""")
        return db.execute(f"""
            SELECT c.commute, c.start, c.goal, c.train, l.kind, l.dep_plan AS dep,
                   date_diff('minute', l.dep_plan, g.arr_plan) AS ride,
                   CASE WHEN l.dep_cancelled OR g.arr_cancelled THEN 9999 ELSE date_diff('minute', g.arr_plan, g.arr_real) END AS delay
            FROM leaving l JOIN commutes c USING (commute) JOIN {files} g ON g.trip = l.trip AND g.station = c.goal
            WHERE g.arr_plan > l.dep_plan AND g.arr_plan < l.dep_plan + INTERVAL 3 HOUR""").df()


def with_buffer(rows: pd.DataFrame, seed: int) -> pd.DataFrame:
    rows = rows.assign(buffer=np.random.default_rng(seed).choice(BUFFERS, len(rows)))
    return rows.assign(good=(rows.delay <= rows.buffer).astype(int))


def fit(rows: pd.DataFrame) -> Model:
    punctual = rows.delay <= 5
    average = punctual.mean()
    counts = pd.concat([pd.DataFrame({"station": rows.start, "good": punctual}), pd.DataFrame({"station": rows.goal, "good": punctual})])
    sums = counts.groupby("station").good.agg(["sum", "count"])
    rates = (sums["sum"] + 50 * average) / (sums["count"] + 50)
    classifier = HistGradientBoostingClassifier(max_iter=300, learning_rate=0.08, min_samples_leaf=200, random_state=1,
                                                monotonic_cst={"buffer": 1}, categorical_features=["type"])
    classifier.fit(features(rows, rates, average), rows.good)
    return Model(classifier, rates, average, 10.0)


def histories(past: pd.DataFrame, future: pd.DataFrame, days: int) -> pd.DataFrame:
    """Future days together with what the last `days` days of the same train looked like."""
    future = future.reset_index(drop=True)
    if days == 0:
        return future.assign(seen=0, seen_good=0)
    last = past.sort_values("dep").groupby("commute").tail(days)
    joined = future.reset_index().merge(last[["commute", "delay"]], on="commute", suffixes=("", "_then"))
    good = (joined.delay_then <= joined.buffer).groupby(joined["index"])
    future["seen"] = good.size().reindex(future.index, fill_value=0)
    future["seen_good"] = good.sum().reindex(future.index, fill_value=0)
    return future[future.seen == days]


def train(data: Path) -> dict:
    rows = sample_commutes(data / "stops")
    print(f"{rows.commute.nunique():,} commutes on {len(rows):,} days", flush=True)
    month = rows.dep.dt.strftime("%Y-%m")
    months = sorted(month.unique())
    test_months, tune_months = months[-TEST_MONTHS:], months[-TEST_MONTHS - TUNE_MONTHS:-TEST_MONTHS]
    rows = with_buffer(rows, seed=1)
    unknown = rows.commute % 4 == 0  # trains the model never gets to see
    past = ~month.isin(test_months + tune_months)
    model = fit(rows[past & ~unknown])

    tune = histories(rows[past & unknown], rows[month.isin(tune_months) & unknown], 10)
    guess = model.expect(tune)
    strengths = [1, 2, 3, 5, 8, 12, 20, 30, 50, 80]
    model.strength = float(min(strengths, key=lambda s: brier_score_loss(tune.good, combine(tune.seen_good, tune.seen, guess, s))))

    before = rows[~month.isin(test_months) & unknown]
    future = rows[month.isin(test_months) & unknown]
    comparison = []
    for days in HISTORY:
        test = histories(before, future, days)
        guess = model.expect(test)
        count = (test.seen_good + test.buffer.map(rows[past].groupby("buffer").good.mean())) / (test.seen + 1)
        both = combine(test.seen_good, test.seen, guess, model.strength)
        comparison.append({"days": days, "tested": len(test), "counting": brier_score_loss(test.good, count),
                           "model": brier_score_loss(test.good, guess), "both": brier_score_loss(test.good, both)})
    bins = pd.cut(both, np.linspace(0, 1, 11), include_lowest=True)
    table = pd.DataFrame({"said": np.asarray(both), "was": test.good.to_numpy()}).groupby(np.asarray(bins.cat.codes)).agg(
        said=("said", "mean"), was=("was", "mean"), count=("was", "size"))
    report = {"tested_on": test_months, "strength": model.strength, "commutes": int(rows.commute.nunique()),
              "comparison": comparison, "calibration": table.round(4).to_dict("records")}
    joblib.dump(model, data / "model.joblib")
    (data / "report.json").write_text(json.dumps(report, indent=1))
    return report
