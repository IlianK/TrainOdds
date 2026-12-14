import unittest

from trainodds.legs import Trains
from trainodds.replay import LONGEST_WAIT, Board, Wish, days_in, hours_to_search, outcome, regular_trains, replay, timetable

from .world import World

EVERY_DAY = tuple(range(7))


def run(world, wish, *route, regional_only=False):
    """All options as {departure: (option, days)}."""
    trains = Trains(world.save())
    boards = [Board(trains.legs(a, b, regional_only)) for a, b in zip(route, route[1:])]
    days = days_in(boards[0].legs, wish.weekdays)
    options = timetable(regular_trains(boards, wish, days, *hours_to_search(wish)), wish)
    return {"%02d:%02d" % divmod(o["leaves"] % 1440, 60): (o, replay(boards, o, wish, days)) for o in options}


def wish(by="08:20", **more):
    hour, minute = map(int, by.split(":"))
    return Wish(**{"by": hour * 60 + minute, "tolerance": 5, "weekdays": EVERY_DAY, **more})


class ReplayTest(unittest.TestCase):
    def test_only_the_own_arrival_counts(self):
        world = World()
        world.daily("RE 1", [("A", "07:00"), ("B", "08:00")], delays={3: 18, 4: 25, 5: 26, 6: 60})
        _, days = run(world, wish(), ["A"], ["B"])["07:00"]
        self.assertEqual([d.late for d in days[2:7]], [-20, -2, 5, 6, 40])
        self.assertEqual([outcome(d, 5) for d in days[2:7]], ["ok", "ok", "ok", "late", "very"])
        self.assertEqual(outcome(days[4], 0), "late")

    def test_a_cancelled_train_means_waiting_for_the_next(self):
        world = World()
        world.daily("RE 1", [("A", "07:00"), ("B", "07:30")], cancelled={2, 3})
        world.daily("RE 2", [("A", "07:40"), ("B", "08:15")], delays={3: 30})
        _, days = run(world, wish(), ["A"], ["B"])["07:00"]
        self.assertEqual([d.cancelled for d in days[:5]], [False, False, True, True, False])
        self.assertEqual([d.delay for d in days[:5]], [0, 0, 45, 75, 0])
        self.assertEqual(days[2].late, -5)
        self.assertEqual(days[3].ride[0]["train"], "RE 2")

    def test_stranded_without_another_train(self):
        world = World()
        world.daily("RE 1", [("A", "07:00"), ("B", "07:30")], cancelled={2})
        _, days = run(world, wish(), ["A"], ["B"])["07:00"]
        self.assertEqual((days[2].delay, days[2].ride), (LONGEST_WAIT, []))

    def test_takes_what_promises_to_be_first_not_what_turns_out_first(self):
        world = World()
        # On day 2 the express leaves on time but gets stuck on the way
        world.daily("ICE 1", [("A", "07:00"), ("B", "07:30")], kind="long", weekdays=[0, 1, 3, 4, 5, 6])
        world.daily("ICE 1", [("A", "07:00"), ("B", "07:30")], kind="long", weekdays=[2], arr_delay=50)
        world.daily("RB 1", [("A", "07:05"), ("B", "08:00")])
        _, days = run(world, wish(), ["A"], ["B"])["07:00"]
        self.assertEqual(days[2].delay, 50)

    def test_a_late_train_is_swapped_for_one_that_leaves_before_it(self):
        world = World()
        world.daily("RE 1", [("A", "07:00"), ("B", "07:30")], delays={2: 60})
        world.daily("RE 2", [("A", "07:20"), ("B", "07:55")])
        _, days = run(world, wish(), ["A"], ["B"])["07:00"]
        self.assertEqual((days[2].delay, days[2].cancelled), (25, False))

    def test_missed_connection(self):
        world = World()
        world.daily("RB 1", [("A", "07:00"), ("C", "07:30")], delays={4: 6, 5: 10})
        for time, end in (("07:40", "08:00"), ("08:10", "08:30"), ("08:40", "09:00")):
            world.daily("RE 9", [("C", time), ("B", end)])
        option, days = run(world, wish(change=5), ["A"], ["C"], ["B"])["07:00"]
        self.assertEqual(option["trains"], ["RB 1", "RE 9"])
        self.assertEqual([d.delay for d in days[3:6]], [0, 30, 30])
        self.assertEqual([d.missed for d in days[3:6]], [False, True, True])

    def test_connection_waits_when_it_is_late_itself(self):
        world = World()
        world.daily("RB 1", [("A", "07:00"), ("C", "07:30")], delays={4: 20})
        world.daily("RE 9", [("C", "07:40"), ("B", "08:00")], delays={4: 20})
        _, days = run(world, wish(), ["A"], ["C"], ["B"])["07:00"]
        self.assertEqual((days[4].delay, days[4].missed), (20, False))

    def test_options_fit_the_time(self):
        world = World()
        for time, end in (("06:50", "07:20"), ("07:50", "08:20"), ("08:00", "08:21"), ("08:30", "08:50"), ("09:30", "09:50")):
            world.daily("RE 1", [("A", time), ("B", end)])
        self.assertEqual(list(run(world, wish(), ["A"], ["B"])), ["06:50", "07:50"])
        self.assertEqual(list(run(world, wish(by="08:21"), ["A"], ["B"])), ["06:50", "07:50", "08:00"])
        self.assertEqual(list(run(world, wish(by="08:10", leaving=True), ["A"], ["B"])), ["08:30", "09:30"])

    def test_slower_trains_are_left_out(self):
        world = World()
        world.daily("RB 1", [("A", "07:00"), ("B", "08:15")])
        world.daily("RE 1", [("A", "07:10"), ("B", "07:40")])
        self.assertEqual(list(run(world, wish(), ["A"], ["B"])), ["07:10"])

    def test_several_stations_per_place(self):
        world = World()
        # On Tuesdays the train is moved to the other station
        world.daily("RE 1", [("A", "07:00"), ("B1", "07:30")], weekdays=[0, 2, 3, 4, 5, 6])
        world.daily("RE 1", [("A", "07:00"), ("B2", "07:33")], weekdays=[1])
        _, both = run(world, wish(), ["A"], ["B1", "B2"])["07:00"]
        _, one = run(world, wish(), ["A"], ["B1"])["07:00"]
        self.assertEqual((len(both), len(one)), (56, 48))

    def test_direction_goes_by_the_time(self):
        world = World()
        world.daily("RE 1", [("A", "07:00"), ("B", "07:30")])
        world.daily("RE 1", [("B", "07:40"), ("A", "08:10")])
        self.assertEqual(list(run(world, wish(), ["B"], ["A"])), ["07:40"])

    def test_across_midnight(self):
        world = World()
        world.daily("RE 1", [("A", "23:50"), ("B", "24:20")], delays={5: 30})
        options = run(world, wish(by="01:00"), ["A"], ["B"])
        self.assertEqual(sorted(d.delay for d in options["23:50"][1])[-2:], [0, 30])
        _, home = run(world, wish(by="23:30", leaving=True), ["A"], ["B"])["23:50"]
        self.assertEqual(len(home), 56)

    def test_weekdays_and_regional_only(self):
        world = World()
        world.daily("ICE 1", [("A", "07:10"), ("B", "07:30")], kind="long")
        world.daily("RE 1", [("A", "07:00"), ("B", "07:40")], weekdays=[0, 1])
        found = run(world, wish(weekdays=(0, 1, 2)), ["A"], ["B"], regional_only=True)
        self.assertEqual(list(found), ["07:00"])
        self.assertEqual(len(found["07:00"][1]), 16)

    def test_replacement_trains_help_but_are_no_option(self):
        world = World()
        world.daily("RE 1", [("A", "07:00"), ("B", "07:30")], cancelled={9})
        world.run(world.days[9], "RE 1x", [("A", "07:20"), ("B", "07:50")], unplanned=True)
        found = run(world, wish(), ["A"], ["B"])
        self.assertEqual(list(found), ["07:00"])
        self.assertEqual(found["07:00"][1][9].delay, 20)

    def test_impossible_arrival_is_repaired(self):
        world = World()
        world.daily("RE 1", [("A", "07:00"), ("B", "07:30")], weekdays=range(6))
        world.daily("RE 1", [("A", "07:00"), ("B", "07:30")], weekdays=[6], delays={6: 45}, arr_delay=0)
        _, days = run(world, wish(), ["A"], ["B"])["07:00"]
        self.assertEqual(days[6].delay, 45)

    def test_hours_early_is_a_wrong_report(self):
        world = World()
        world.daily("RE 1", [("A", "07:00"), ("B", "07:30")], delays={2: -120, 3: -4})
        _, days = run(world, wish(), ["A"], ["B"])["07:00"]
        self.assertEqual([d.delay for d in days[1:4]], [0, 0, -4])


if __name__ == "__main__":
    unittest.main()
