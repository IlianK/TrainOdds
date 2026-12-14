import json
import threading
import unittest
from types import SimpleNamespace
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import urlopen

import numpy as np

from trainodds import backtest
from trainodds.model import combine, likely_range
from trainodds.replay import Day, Wish
from trainodds.server import serve
from trainodds.service import Problem, Service, after_bad_day, grouped, lately

from .world import World

WORK = Wish(by=500, tolerance=5, weekdays=tuple(range(7)))


def commute() -> World:
    world = World()
    world.daily("RE 1", [("A", "07:00"), ("B", "07:30")])
    world.daily("RE 2", [("A", "07:30"), ("B", "08:00")], delays={i: 30 for i in range(0, 56, 14)})
    world.daily("RE 3", [("A", "07:45"), ("B", "08:18")], delays={i: 30 for i in range(0, 56, 2)})
    return world


def some_days(results: str, start="2026-06-01"):
    first = np.datetime64(start)
    return [Day(str(first + np.timedelta64(i, "D")), 0, 0, False, False) for i in range(len(results))], [{"o": "ok", "x": "late"}[r] for r in results]


class AdviceTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.world = commute()
        cls.service = Service(cls.world.save())

    def check(self, goal, wish=WORK):
        answer = self.service.check(["A"], ["B"], wish, False, goal)
        return answer["options"][answer["advice"]["take"]], answer

    def test_latest_train_that_is_good_enough(self):
        self.assertEqual(self.check(0.9)[0]["leaves"], "07:30")
        self.assertEqual(self.check(0.95)[0]["leaves"], "07:00")
        self.assertEqual(self.check(0.4)[0]["leaves"], "07:45")

    def test_best_train_if_none_is_good_enough(self):
        option, answer = self.check(0.99)
        self.assertEqual((option["leaves"], answer["advice"]["reached"]), ("07:00", False))

    def test_price_of_the_safe_train(self):
        self.assertEqual(self.check(0.95)[1]["advice"]["minutes_a_week"], 30 * 7)

    def test_numbers_add_up(self):
        for option in self.check(0.9)[1]["options"]:
            self.assertEqual(sum(option["counts"].values()), option["days"])
            self.assertEqual(sum(option["reasons"].values()), option["days"] - option["counts"]["ok"])
            for part in ("weekdays", "months"):
                self.assertEqual(sum(r["ok"] for r in option[part]["rows"]), option["counts"]["ok"])
            self.assertEqual(len(option["log"]), option["days"])
            self.assertLessEqual(option["low"], option["estimate"])
            self.assertLessEqual(option["estimate"], option["high"])

    def test_way_home_takes_the_train_that_is_safely_there_first(self):
        world = World()
        world.daily("RE 1", [("A", "17:00"), ("B", "17:30")], delays={i: 60 for i in range(0, 56, 3)})
        world.daily("RB 1", [("A", "17:05"), ("B", "17:45")])
        wish = Wish(by=1020, leaving=True, weekdays=tuple(range(7)))
        service = Service(world.save())
        answer = service.check(["A"], ["B"], wish, False, 0.9)
        take = answer["options"][answer["advice"]["take"]]
        self.assertEqual((take["leaves"], take["sure_by"]), ("17:00", "17:45"))  # if it's late, the other one is still there
        answer = service.check(["A"], ["B"], wish, False, 0.5)
        self.assertEqual(answer["options"][answer["advice"]["take"]]["sure_by"], "17:30")

    def test_whole_day(self):
        world = commute()
        world.daily("RB 9", [("A", "05:00"), ("B", "06:00")])
        world.daily("RB 9", [("A", "06:50"), ("B", "07:50")])  # the 07:00 beats it
        world.daily("RE 4", [("A", "07:50"), ("B", "08:23")])  # 3 minutes after the wanted time
        world.daily("RE 5", [("A", "09:00"), ("B", "09:30")], delays={i: 10 for i in range(0, 56, 2)})
        service = Service(world.save())
        short = service.check(["A"], ["B"], WORK, False, 0.9)
        full = service.check(["A"], ["B"], WORK, False, 0.9, every=True)
        options = {o["leaves"]: o for o in full["options"]}
        self.assertEqual(list(options), ["05:00", "06:50", "07:00", "07:30", "07:45", "07:50", "09:00"])
        self.assertEqual([t for t, o in options.items() if o["fits"]], [o["leaves"] for o in short["options"]])
        self.assertEqual([t for t, o in options.items() if o["slower"]], ["06:50"])
        self.assertEqual(options["06:50"]["log"][0]["ride"][0]["arr"], "07:50")  # itself, not the faster one
        self.assertEqual(options["09:00"]["counts"], {"ok": 28, "late": 28, "very": 0})

    def test_whole_day_does_not_depend_on_the_time(self):
        service = Service(commute().save())
        answers = [service.check(["A"], ["B"], Wish(by=by, leaving=leaving), False, 0.9, every=True)["options"]
                   for by, leaving in ((510, False), (180, False), (420, True), (1200, True))]
        for options in answers:
            for option in options:
                del option["fits"]
            self.assertEqual(options, answers[0])

    def test_problems_are_explained(self):
        for start, goal, wish in ((["A"], ["X"], WORK), (["A"], ["A"], WORK), (["A"], [], WORK), ([], ["B"], WORK), (["B"], ["A"], WORK),
                                  (["A"], ["B"], Wish(weekdays=())), (["A"], ["B"], Wish(tolerance=-1)), (["A"], ["B"], Wish(by=360))):
            for direct in (True, False):
                with self.subTest(start=start, goal=goal, wish=wish, direct=direct), self.assertRaises(Problem):
                    self.service.check(start, goal, wish, False, 0.9, direct=direct)

    def test_station_search(self):
        world = World(days=1)
        for name in ("Köln Hbf", "Köln Messe/Deutz", "Frankfurt (Main) Hbf", "Alt Köln", "Berlin Hauptbahnhof"):
            world.daily("RE 1", [(name, "07:00"), ("B", "07:30")])
        world.daily("RE 1", [("Köln Hbf", "08:00"), ("B", "08:30")])
        service = Service(world.save())
        self.assertEqual(service.search("köln")[0], "Köln Hbf")
        self.assertEqual(service.search("KÖLN")[-1], "Alt Köln")
        self.assertEqual(service.search("main frank"), ["Frankfurt (Main) Hbf"])
        self.assertEqual(service.search("berlin hbf"), ["Berlin Hauptbahnhof"])
        self.assertEqual(service.search("köln haupt"), ["Köln Hbf"])
        self.assertEqual(service.search("%"), [])
        self.assertEqual(service.search("("), ["Frankfurt (Main) Hbf"])


class PatternTest(unittest.TestCase):
    def test_bad_days_in_a_row(self):
        streaks = after_bad_day(*some_days("ooooooooooxxxxxxoooooooooooooxxxxxxooooooooo"))
        self.assertTrue(streaks["real"])
        self.assertGreater(streaks["after_bad"], 0.8)
        self.assertFalse(after_bad_day(*some_days("oooxooooooxooooooooxooooxoooo"))["real"])
        self.assertIsNone(after_bad_day(*some_days("ooooo"))["after_bad"])

    def test_gaps_are_not_yesterday(self):
        days, codes = some_days("xx")
        days[1].date = "2026-07-01"
        self.assertEqual(after_bad_day(days, codes)["bad_days"], 0)

    def test_weekday_differences(self):
        weekday = lambda d: np.datetime64(d.date).astype("datetime64[D]").astype(int) % 7
        self.assertTrue(grouped(*some_days("xoooooo" * 10), weekday)["real"])
        self.assertFalse(grouped(*some_days("ooooooo" * 10), weekday)["real"])

    def test_lately(self):
        self.assertTrue(lately(*some_days("o" * 100 + "xo" * 30))["real"])
        self.assertFalse(lately(*some_days("o" * 160))["real"])
        self.assertIsNone(lately(*some_days("o" * 20)))


class BacktestTest(unittest.TestCase):
    def test_past_advice_is_compared_with_the_months_after(self):
        world = World("2026-01-01", days=181)
        # Reliable until the end of April, then late every second day
        late = {i: 60 for i, day in enumerate(world.days) if day.month > 4 and i % 2}
        world.daily("RE 1", [("A", "07:00"), ("B", "07:30")], delays=late)
        backtest.start(world.save(monthly=True))
        found = backtest.ask(("A", "B", 480))
        workdays = sum(day.month > 4 and day.weekday() < 5 for day in world.days)
        good = sum(day.month > 4 and day.weekday() < 5 and i not in late for i, day in enumerate(world.days))
        goal, said, was, days = found["arrive"][0]
        self.assertGreater(said, 0.97)
        self.assertEqual((was, days), (good, workdays))
        self.assertEqual(backtest.ask(("A", "B", 420))["leave"][0][2:], (good, workdays))

    def test_a_later_timetable_on_some_days(self):
        world = World("2026-01-01", days=181)
        world.daily("RE 1", [("A", "07:00"), ("B", "07:30")], weekdays=range(4))
        world.daily("RE 1", [("A", "07:02"), ("B", "07:32")], weekdays=range(4, 7))
        backtest.start(world.save(monthly=True))
        goal, said, was, days = backtest.ask(("A", "B", 450))["arrive"][0]
        self.assertEqual((was, days), (34, 34))  # without the Fridays, when it arrives too late

    def test_summary_counts_days_not_routes(self):
        row, = backtest.summary([(0.9, 1.0, 10, 10), (0.9, 0.5, 10, 30)])
        self.assertEqual((row["said"], row["was"], row["advice"]), (0.625, 0.5, 2))


class EstimateTest(unittest.TestCase):
    def test_the_model_counts_less_with_more_days(self):
        self.assertAlmostEqual(combine(0, 0, 0.7, 12), 0.7)
        self.assertAlmostEqual(combine(6, 12, 1.0, 12), 0.75)
        self.assertAlmostEqual(combine(500, 1000, 1.0, 12), 0.5, places=1)

    def test_the_range_gets_narrower(self):
        few, many = likely_range(9, 10, 0.9, 12), likely_range(270, 300, 0.9, 12)
        self.assertLess(many[1] - many[0], few[1] - few[0])

    def test_the_model_is_asked_with_the_right_buffer(self):
        service, asked = Service(commute().save()), []
        service.model = SimpleNamespace(strength=12.0, expect=lambda rows: asked.append(rows) or np.full(len(rows), 0.8))
        service.check(["A"], ["B"], WORK, False, 0.9)
        self.assertEqual([rows.buffer.iloc[0] for rows in asked], [55, 25, 7])
        self.assertEqual([len(rows) for rows in asked], [7, 7, 7])


class ServerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.world = commute()
        cls.server = serve(cls.world.save(), 0, demo=True)
        cls.address = f"http://127.0.0.1:{cls.server.server_port}"
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def get(self, path, **query):
        try:
            with urlopen(f"{self.address}{path}?{urlencode(query, doseq=True)}") as reply:
                return reply.status, reply.read()
        except HTTPError as error:
            with error:
                return error.code, error.read()

    def test_pages(self):
        for path in ("/", "/style.css", "/app.js"):
            self.assertEqual(self.get(path)[0], 200)
        for path in ("/../server.py", "/server.py", "/web/app.js", "/%2e%2e/server.py"):
            self.assertEqual(self.get(path)[0], 404)

    def test_only_this_computer(self):
        self.assertEqual(self.server.server_address[0], "127.0.0.1")

    def test_question(self):
        status, body = self.get("/api/check", **{"from": "A", "to": "B", "days": "0123456", "goal": "0.9"})
        self.assertEqual(status, 200)
        answer = json.loads(body)
        self.assertEqual(answer["options"][answer["advice"]["take"]]["leaves"], "07:30")
        self.assertFalse(answer["every"])
        self.assertEqual(answer["numbers"], {})  # no links without station numbers
        self.assertTrue(json.loads(self.get("/api/check", **{"from": "A", "to": "B", "every": "yes"})[1])["every"])

    def test_wrong_questions(self):
        for wrong in ({"by": "25:00"}, {"by": "x"}, {"by": ""}, {"tolerance": "ten"}, {"tolerance": ""}, {"tolerance": "-3"}, {"goal": "nan"}, {"goal": "2"},
                      {"days": ""}, {"to": ""}, {"to": "X'; DROP"}, {"tolerance": "99999999999"}):
            with self.subTest(wrong=wrong):
                status, body = self.get("/api/check", **{"from": "A", "to": "B", **wrong})
                self.assertEqual(status, 400)
                self.assertTrue(json.loads(body)["problem"])

    def test_about(self):
        self.assertEqual(json.loads(self.get("/api/about")[1])["months"], ["2026-06"])


if __name__ == "__main__":
    unittest.main()
