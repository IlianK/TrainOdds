import unittest

from trainodds.replay import Wish
from trainodds.routes import find_routes
from trainodds.service import Problem, Service

from .world import World

EVERY_DAY = tuple(range(7))
WORK = Wish(by=600, weekdays=EVERY_DAY)


def routes(world, change=5, regional_only=False, weekdays=EVERY_DAY):
    return find_routes(world.save(), ("A",), ("B",), change, regional_only, weekdays)


def one_change() -> World:
    world = World()
    world.daily("RB 1", [("A", "07:00"), ("C", "07:30"), ("D", "07:50")])
    world.daily("RE 1", [("C", "07:40"), ("B", "08:10")])
    world.daily("RE 2", [("D", "08:00"), ("B", "08:50")])
    return world


class RoutesTest(unittest.TestCase):
    def test_the_quickest_place_to_change(self):
        self.assertEqual(routes(one_change()), [("C",)])

    def test_time_to_change(self):
        self.assertEqual(routes(one_change(), change=10), [("C",)])
        self.assertEqual(routes(one_change(), change=11), [])
        world = one_change()
        world.daily("RE 3", [("D", "08:05"), ("B", "08:55")])
        self.assertEqual(routes(world, change=11), [("D",)])

    def test_two_changes(self):
        world = World()
        world.daily("RB 1", [("A", "07:00"), ("C", "07:30")])
        world.daily("ICE 1", [("C", "07:40"), ("D", "09:00")], kind="long")
        world.daily("RB 2", [("D", "09:10"), ("B", "09:30")])
        self.assertEqual(routes(world), [("C", "D")])
        self.assertEqual(routes(world, regional_only=True), [])

    def test_a_change_has_to_save_ten_minutes(self):
        for arrival, expected in (("08:19", []), ("08:21", [("C",)])):
            world = one_change()
            world.daily("RE 9", [("A", "07:00"), ("B", arrival)])
            self.assertEqual(routes(world), expected)

    def test_not_backwards_in_time(self):
        world = World()
        world.daily("RB 1", [("A", "07:00"), ("C", "07:30")])
        world.daily("RE 1", [("C", "07:20"), ("B", "07:50")])
        self.assertEqual(routes(world), [])

    def test_only_on_the_days_you_travel(self):
        world = one_change()
        world.daily("RE 5", [("C", "07:36"), ("B", "07:50")], weekdays=[5, 6])
        world.daily("RB 5", [("A", "09:00"), ("E", "09:30")], weekdays=[5, 6])
        world.daily("RE 6", [("E", "09:40"), ("B", "10:00")])
        self.assertEqual(routes(world, weekdays=(0, 1, 2, 3, 4)), [("C",)])
        self.assertEqual(sorted(routes(world, weekdays=(5, 6))), [("C",), ("E",)])

    def test_a_single_odd_day_is_no_route(self):
        world = one_change()
        world.run(world.days[-2], "RB 7", [("A", "07:10"), ("E", "07:20")])
        world.run(world.days[-2], "RE 7", [("E", "07:30"), ("B", "07:40")])
        self.assertEqual(routes(world), [("C",)])


class ConnectionTest(unittest.TestCase):
    def test_direct_trains_and_changes_are_compared(self):
        world = one_change()
        world.daily("RE 9", [("A", "06:30"), ("B", "07:45")])
        world.daily("RE 9", [("A", "06:50"), ("B", "08:30")])  # slower than changing in C
        service = Service(world.save())
        answer = service.check(["A"], ["B"], WORK, False, 0.9, direct=False)
        self.assertEqual([(o["leaves"], [leg["goal"] for leg in o["journey"]["legs"]], o["trains"]) for o in answer["options"]],
                         [("06:30", ["B"], ["RE 9"]), ("07:00", ["C", "B"], ["RB 1", "RE 1"])])
        self.assertEqual(answer["advice"]["take"], 1)
        direct = service.check(["A"], ["B"], WORK, False, 0.9)
        self.assertEqual([o["leaves"] for o in direct["options"]], ["06:30", "06:50"])
        day = service.check(["A"], ["B"], WORK, False, 0.9, every=True, direct=False)
        self.assertEqual([(o["leaves"], o["slower"]) for o in day["options"]], [("06:30", False), ("06:50", True), ("07:00", False)])

    def test_a_risky_connection_is_not_recommended(self):
        world = World()
        late = {i: 10 for i in range(0, 56, 2)}
        world.daily("RB 1", [("A", "07:00"), ("C", "07:30")])
        world.daily("RB 1", [("A", "08:00"), ("C", "08:30")], delays=late)
        for leaves, arrives in (("07:38", "08:10"), ("08:38", "09:10"), ("10:38", "11:10")):
            world.daily("RE 1", [("C", leaves), ("B", arrives)])
        answer = Service(world.save()).check(["A"], ["B"], WORK, False, 0.9, direct=False)
        options = {o["leaves"]: o for o in answer["options"]}
        self.assertEqual((options["07:00"]["missed"], options["08:00"]["missed"]), (0, 28))
        self.assertEqual(answer["options"][answer["advice"]["take"]]["leaves"], "07:00")

    def test_every_train_and_every_change(self):
        world = World()
        # The first train is a little late every second day, the second one is always on time but cancelled twice
        world.daily("RB 1", [("A", "07:00"), ("C", "07:30")], delays={i: 4 for i in range(0, 56, 2)})
        world.daily("RE 1", [("C", "07:38"), ("B", "08:10")], cancelled={0, 1})
        world.daily("RE 1", [("C", "08:38"), ("B", "09:10")])
        option, = [o for o in Service(world.save()).check(["A"], ["B"], WORK, False, 0.9, direct=False)["options"] if o["leaves"] == "07:00"]
        first, second = option["journey"]["legs"]
        self.assertEqual([(leg["train"], leg["start"], leg["dep"], leg["goal"], leg["arr"]) for leg in (first, second)],
                         [("RB 1", "A", "07:00", "C", "07:30"), ("RE 1", "C", "07:38", "B", "08:10")])
        self.assertEqual((first["counts"], first["cancelled"]), ({"ok": 56, "late": 0, "very": 0}, 0))
        self.assertEqual((second["counts"], second["cancelled"]), ({"ok": 54, "late": 0, "very": 2}, 2))
        self.assertEqual(option["journey"]["changes"], [{"works": 27, "too_late": 27, "cancelled": 2}])
        self.assertEqual(option["missed"], 29)

    def test_a_sooner_train_is_not_a_missed_connection(self):
        world = World()
        world.daily("RB 1", [("A", "07:00"), ("C", "07:30")])
        world.daily("RE 1", [("C", "07:38"), ("B", "08:10")], delays={i: 30 for i in range(10)})
        world.daily("RE 2", [("C", "07:50"), ("B", "08:25")])
        option, = [o for o in Service(world.save()).check(["A"], ["B"], WORK, False, 0.9, direct=False)["options"] if o["leaves"] == "07:00"]
        self.assertEqual(option["journey"]["changes"], [{"works": 56, "too_late": 0, "cancelled": 0}])
        self.assertEqual(option["missed"], 0)

    def test_the_station_a_train_really_stops_at(self):
        world = World()
        world.daily("RE 1", [("A", "07:00"), ("B2", "07:30")])
        world.daily("RE 2", [("A", "08:00"), ("B1", "08:30")])
        options = Service(world.save()).check(["A"], ["B1", "B2"], WORK, False, 0.9)["options"]
        self.assertEqual([o["journey"]["legs"][0]["goal"] for o in options], ["B2", "B1"])

    def test_no_connection(self):
        world = one_change()
        world.daily("RB 8", [("X", "07:00"), ("Y", "07:30")])
        with self.assertRaisesRegex(Problem, "two changes"):
            Service(world.save()).check(["A"], ["X"], WORK, False, 0.9, direct=False)


if __name__ == "__main__":
    unittest.main()
