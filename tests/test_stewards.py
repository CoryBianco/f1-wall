import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

from f1wall.race import RaceModel, steward_action  # noqa: E402
from f1wall.state import FeedState  # noqa: E402


class StewardActionTest(unittest.TestCase):
    def test_real_messages(self):
        cases = {
            # from the 2026 Qatar GP feed
            "INCIDENT INVOLVING CARS 41 (LIN) AND 30 (LAW) NOTED - CAUSING A COLLISION (19:03:53)": ("investigation", None),
            "FIA STEWARDS: TURN 2 INCIDENT INVOLVING CARS 41 (LIN) AND 30 (LAW) REVIEWED NO FURTHER INVESTIGATION - CAUSING A COLLISION (19:03:53)": ("cleared", None),
            "FIA STEWARDS: INCIDENT INVOLVING CAR 18 (STR) UNDER INVESTIGATION - UNSAFE RELEASE (19:16:24)": ("investigation", None),
            "FIA STEWARDS: INCIDENT INVOLVING CAR 18 (STR) WILL BE INVESTIGATED AFTER THE RACE - UNSAFE RELEASE (19:16:24)": ("investigation", None),
            "CAR 6 (HAD) TIME 1:28.157 DELETED - TRACK LIMITS AT TURN 10 LAP 19 19:32:00": None,
            "CAR 18 (STR) LAP DELETED - TRACK LIMITS AT TURN 4 LAP 24 19:40:12 (PIT)": None,
            # penalty wording F1 uses
            "FIA STEWARDS: 5 SECOND TIME PENALTY FOR CAR 6 (HAD) - TRACK LIMITS": ("penalty", "5S"),
            "FIA STEWARDS: 10 SECOND TIME PENALTY FOR CAR 44 (HAM) - CAUSING A COLLISION": ("penalty", "10S"),
            "FIA STEWARDS: DRIVE THROUGH PENALTY FOR CAR 1 (VER) - PIT LANE SPEEDING": ("penalty", "DT"),
            "FIA STEWARDS: 10 SECOND STOP AND GO PENALTY FOR CAR 55 (SAI) - FALSE START": ("penalty", "SG"),
            "FIA STEWARDS: PENALTY SERVED - 5 SECOND TIME PENALTY FOR CAR 6 (HAD) - TRACK LIMITS": ("served", None),
            "FIA STEWARDS: 5 PLACE GRID PENALTY FOR CAR 16 (LEC) - IMPEDING": None,
            "RACE START": None,
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.assertEqual(steward_action(text), expected)


def snapshot(messages):
    return {
        "kind": "snapshot",
        "data": {
            "DriverList": {"6": {"Tla": "HAD", "TeamColour": "3671C6"}, "1": {"Tla": "VER", "TeamColour": "3671C6"}},
            "TimingData": {
                "Lines": {
                    "6": {"Position": "1", "BestLapTime": {"Value": "1:30.000"}},
                    "1": {"Position": "2", "BestLapTime": {"Value": "1:29.512"}},
                }
            },
            "RaceControlMessages": {"Messages": [{"Category": "Other", "Message": m} for m in messages]},
        },
    }


def rc(index, message):
    return {"kind": "feed", "topic": "RaceControlMessages", "data": {"Messages": {str(index): {"Category": "Other", "Message": message}}}}


class RaceModelBadgesTest(unittest.TestCase):
    def test_badges_follow_the_stewards(self):
        state = FeedState()
        state.apply(snapshot(["FIA STEWARDS: 5 SECOND TIME PENALTY FOR CAR 6 (HAD) - TRACK LIMITS"]))
        race = RaceModel(state)
        race.update(0)
        had, ver = race.cars
        self.assertEqual(had.penalty, "5S")
        self.assertFalse(had.fastest)
        self.assertTrue(ver.fastest)
        self.assertIsNone(race.alert, "messages already there when we join aren't announced")

        state.apply(rc(1, "INCIDENT INVOLVING CAR 1 (VER) NOTED - LEAVING THE TRACK AND GAINING AN ADVANTAGE"))
        race.update(1)
        self.assertTrue(race.cars[1].investigation)

        state.apply(rc(2, "FIA STEWARDS: 5 SECOND TIME PENALTY FOR CAR 1 (VER) - LEAVING THE TRACK AND GAINING AN ADVANTAGE"))
        race.update(2)
        ver = race.cars[1]
        self.assertEqual(ver.penalty, "5S")
        self.assertFalse(ver.investigation, "a penalty replaces the investigation")
        self.assertEqual(race.alert.text, "PENALTY VER")

        state.apply(rc(3, "FIA STEWARDS: PENALTY SERVED - 5 SECOND TIME PENALTY FOR CAR 6 (HAD) - TRACK LIMITS"))
        race.update(3)
        self.assertIsNone(race.cars[0].penalty)


if __name__ == "__main__":
    unittest.main()
