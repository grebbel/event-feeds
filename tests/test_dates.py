import sys
import unittest
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from feeds import dutch_when

TODAY = date(2026, 12, 28)


class Dates(unittest.TestCase):
    def check(self, text, start, end=None, rrule=None, today=TODAY):
        got = dutch_when(text, today)
        self.assertEqual(got[0].isoformat()[:16], start)
        self.assertEqual(got[1].isoformat()[:16] if got[1] else None, end)
        self.assertEqual(got[2], rrule)

    def test_year_rolls_over(self):
        self.check("Zondag 3 januari, 15.00 uur", "2027-01-03T15:00")

    def test_recent_past_stays_in_this_year(self):
        self.check("Zondag 20 December, 15.00 uur", "2026-12-20T15:00")

    def test_door_time_is_not_start_time(self):
        self.check("Vrijdag 22 januari 19.30 uur deur open – 20.00 uur  start", "2027-01-22T20:00")

    def test_word_between_day_and_date(self):
        self.check("Vrijdag avond 12 februari, 20:30 uur", "2027-02-12T20:30")

    def test_end_after_midnight(self):
        self.check("Zaterdag 16 januari, 21.00 tot 01.00 uur", "2027-01-16T21:00", "2027-01-17T01:00")

    def test_weekly(self):
        self.check("Iedere zondag, 10.00 tot 12.00 uur", "2027-01-03T10:00", "2027-01-03T12:00", "FREQ=WEEKLY")

    def test_no_time(self):
        self.check("Zaterdag 16 januari", "2027-01-16")

    def test_not_a_date(self):
        self.assertIsNone(dutch_when("Lees meer...", TODAY))


if __name__ == "__main__":
    unittest.main()
