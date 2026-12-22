"""A UN 'latest' number must be flagged when newer years are only bounds (e.g. '<2.5'). No network."""
import unittest
from unittest import mock

from app.sdg_data import indicator_map
from app.services import sdg_sources as src

M49 = lambda iso3: "156"  # noqa: E731
UNDERNOURISHMENT = indicator_map.get_indicator("undernourishment")


def row(year, value):
    return {"timePeriodStart": float(year), "value": value,
            "dimensions": {"Reporting Type": "G"}, "attributes": {"Units": "PERCENT"}}


class FakeResponse:
    status_code, headers = 200, {}

    def __init__(self, rows):
        self.rows = rows

    def json(self):
        return {"data": self.rows, "totalPages": 1}


class BoundsTests(unittest.TestCase):
    def setUp(self):
        src.reset_guards()

    def fetch(self, rows):
        with mock.patch.object(src.requests, "get", return_value=FakeResponse(rows)):
            return src.fetch_un_series("CHN", UNDERNOURISHMENT, M49)

    def test_newer_bounds_make_the_latest_number_flagged_as_out_of_date(self):
        rows = [row(y, "2.9") for y in (2007, 2008, 2009)] + [row(y, "<2.5") for y in (2010, 2011, 2012)]
        series = self.fetch(rows)
        self.assertEqual((series.latest.year, series.latest.value), (2009, 2.9))
        warning = [w for w in series.warnings if "Newer values" in w]
        self.assertEqual(len(warning), 1)
        self.assertIn("up to 2012", warning[0])
        self.assertIn("2009", warning[0])

    def test_older_bounds_do_not_flag_a_current_number(self):
        rows = [row(y, "<2.5") for y in (2001, 2002)] + [row(y, "2.7") for y in (2022, 2023)]
        series = self.fetch(rows)
        self.assertEqual(series.latest.year, 2023)
        self.assertFalse(any("Newer values" in w for w in series.warnings))
        self.assertTrue(any("bounds" in w for w in series.warnings))  # the existing skipped-values note stays

    def test_all_numeric_series_has_no_such_warning(self):
        series = self.fetch([row(2022, "9.8"), row(2023, "9.5")])
        self.assertFalse(any("Newer values" in w for w in series.warnings))

    def test_series_of_only_bounds_is_still_no_data(self):
        self.assertIsNone(self.fetch([row(2022, "<2.5"), row(2023, "<2.5")]))


if __name__ == "__main__":
    unittest.main()
