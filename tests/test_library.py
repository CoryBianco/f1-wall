import pathlib
import sys
import tempfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

from f1wall.feed.replay import Replay  # noqa: E402
from f1wall.library import convert, fmt_gap, fmt_time, iso, write_recording  # noqa: E402
from f1wall.race import RaceModel  # noqa: E402
from f1wall.state import FeedState  # noqa: E402

T = 1_764_518_400.0  # lights out


def lap(num, n, start, sectors, statuses=2048):
    return {
        "driver_number": num, "lap_number": n, "date_start": iso(start) if start else None,
        "lap_duration": sum(sectors), "duration_sector_1": sectors[0], "duration_sector_2": sectors[1], "duration_sector_3": sectors[2],
        "segments_sector_1": [statuses] * 4, "segments_sector_2": [statuses] * 4, "segments_sector_3": [2051] * 4, "is_pit_out_lap": False,
    }


def sample_race():
    meta = {"key": 1, "name": "Test Grand Prix", "location": "Testville", "circuit": "Test", "circuit_key": 999, "session": "Race", "start": iso(T - 300)}
    data = {
        "drivers": [
            {"driver_number": 1, "name_acronym": "VER", "team_colour": "3671C6", "last_name": "Verstappen", "team_name": "Red Bull Racing"},
            {"driver_number": 4, "name_acronym": "NOR", "team_colour": "FF8000", "last_name": "Norris", "team_name": "McLaren"},
        ],
        "laps": [
            lap(1, 1, None, [31.0, 30.0, 29.0]), lap(1, 2, T + 90, [30.5, 30.0, 29.5]),
            lap(4, 1, None, [31.5, 30.0, 29.0]), lap(4, 2, T + 90.5, [30.0, 29.0, 29.0], statuses=2049),
        ],
        "position": [
            {"date": iso(T - 200), "driver_number": 1, "position": 1},
            {"date": iso(T - 200), "driver_number": 4, "position": 2},
            {"date": iso(T + 150), "driver_number": 4, "position": 1},
            {"date": iso(T + 150), "driver_number": 1, "position": 2},
        ],
        "intervals": [{"date": iso(T + 160), "driver_number": 1, "gap_to_leader": 0.8, "interval": 0.8}],
        "stints": [
            {"driver_number": 1, "stint_number": 1, "lap_start": 1, "lap_end": 2, "compound": "MEDIUM", "tyre_age_at_start": 0},
            {"driver_number": 4, "stint_number": 1, "lap_start": 1, "lap_end": 2, "compound": "HARD", "tyre_age_at_start": 3},
        ],
        "pit": [],
        "race_control": [
            {"date": iso(T + 20), "category": "Flag", "flag": "YELLOW", "scope": "Sector", "sector": 5, "message": "YELLOW IN TRACK SECTOR 5"},
            {"date": iso(T + 40), "category": "Flag", "flag": "CLEAR", "scope": "Sector", "sector": 5, "message": "CLEAR IN TRACK SECTOR 5"},
            {"date": iso(T + 179), "category": "Flag", "flag": "CHEQUERED", "scope": "Track", "message": "CHEQUERED FLAG"},
        ],
        "starting_grid": [],
        "session_result": [{"driver_number": 4, "position": 1}, {"driver_number": 1, "position": 2}],
    }
    locations = {
        "1": [(T + i, 100.0 + i, 200.0, 0) for i in range(0, 180)],
        "4": [(T + i, 50.0 + i, 210.0, 0) for i in range(0, 180)],
    }
    return meta, data, locations


class FormatTest(unittest.TestCase):
    def test_formats(self):
        self.assertEqual(fmt_time(86.852), "1:26.852")
        self.assertEqual(fmt_time(32.4), "32.400")
        self.assertEqual(fmt_gap(2.3456), "+2.346")
        self.assertEqual(fmt_gap("+1 LAP"), "1L")
        self.assertEqual(fmt_gap("+2 LAPS"), "2L")
        self.assertEqual(fmt_gap(None), "")


class ConvertTest(unittest.TestCase):
    def test_a_converted_race_replays_on_the_wall(self):
        begin, snapshot, events = convert(*sample_race())
        self.assertEqual(begin, T - 60)
        self.assertEqual(snapshot["TimingData"]["Lines"]["1"]["Position"], "1")  # grid from positions before the start
        self.assertEqual(snapshot["LapCount"]["TotalLaps"], 2)

        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp) / "race.jsonl.gz"
            write_recording(path, begin, snapshot, events)
            replay = Replay(path)
            state = FeedState()
            race = RaceModel(state)
            statuses = []
            for t, msg in replay.msgs:
                state.apply(msg)
                race.on_message(t, msg)
                if msg.get("topic") == "TrackStatus":
                    statuses.append(msg["data"]["Status"])
                if abs(t - (T + 60)) < 0.3:
                    race.update(t)
                    mid = {c.tla: c for c in race.cars}
            race.update(replay.msgs[-1][0])

        self.assertEqual(statuses, ["2", "1"])  # yellow, then clear
        self.assertIsNotNone(mid["VER"].xy, "replays carry real car positions")
        self.assertEqual([c.tla for c in race.cars], ["NOR", "VER"])
        self.assertTrue(race.finished)
        nor = race.cars[0]
        self.assertEqual(nor.laps, 2)
        self.assertEqual(nor.best_lap_text, "1:28.000")
        self.assertTrue(nor.fastest)
        self.assertEqual((nor.compound, nor.tyre_age), ("H", 5))
        self.assertEqual(nor.grid, 2)
        self.assertEqual(state.get("LapCount")["CurrentLap"], 2)
        sectors = state.get("TimingData")["Lines"]["4"]["Sectors"]
        self.assertEqual([s["Value"] for s in sectors], ["30.000", "29.000", "29.000"])
        self.assertTrue(sectors[0]["OverallFastest"])


if __name__ == "__main__":
    unittest.main()
