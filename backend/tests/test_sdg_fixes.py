"""Tests for the pinned-group selection, duplicate rows and the World Bank failure threshold. No network."""
import unittest
from unittest import mock

from app.sdg_data import indicator_map
from app.services import sdg_sources as src

M49 = lambda iso3: "356"  # noqa: E731
ELEC = indicator_map.get_indicator("electricity_access")
UNEMP = indicator_map.get_indicator("unemployment_rate")
MATERIAL = indicator_map.get_indicator("domestic_material_consumption_pc")


def row(year, value, **dims):
    dims.setdefault("Reporting Type", "G")
    return {"timePeriodStart": float(year), "value": str(value), "dimensions": dims, "attributes": {"Units": "X"}}


class FakeResponse:
    def __init__(self, payload, status=200):
        self.payload, self.status_code, self.headers = payload, status, {}

    def json(self):
        return self.payload


UNEMPLOYMENT_ROWS = [
    row(y, v, Age=a, Sex=s)
    for y in (2023, 2024)
    for a, v0 in (("15+", 4.0), ("15-24", 15.0), ("25+", 2.0))
    for s, v in (("BOTHSEX", v0 + (0.17 if y == 2024 else 0)), ("FEMALE", v0 + 1), ("MALE", v0 - 1))
] + [row(2020, 12.07, Age="15+", Sex="_O")]

MATERIAL_ROWS = [
    r for code, v in (("ALP", 5.68304), ("NMM", 2.47215), ("BIM", 2.07773)) for r in [
        row(2022, v, **{"Type of product": code}), row(2022, v, **{"Type of product": code})]  # every row twice, as live
]


class PinnedSelectionTests(unittest.TestCase):
    def test_without_a_pin_unemployment_is_ambiguous(self):
        result = src.select_total_rows(UNEMPLOYMENT_ROWS)
        self.assertEqual(result.rows_by_year, {})
        self.assertIn("Age", result.unresolved_dimensions)

    def test_pin_selects_age_15_plus_both_sexes(self):
        result = src.select_total_rows(UNEMPLOYMENT_ROWS, {"Age": "15+"})
        self.assertEqual(result.rows_by_year[2024]["value"], "4.17")
        self.assertEqual(sorted(result.rows_by_year), [2023, 2024])

    def test_pin_to_a_value_the_data_lacks_is_never_guessed(self):
        result = src.select_total_rows(UNEMPLOYMENT_ROWS, {"Age": "99+"})
        self.assertEqual(result.rows_by_year, {})
        self.assertIn("Age", result.unresolved_dimensions)

    def test_identical_duplicate_rows_are_one_observation(self):
        result = src.select_total_rows(MATERIAL_ROWS, {"Type of product": "ALP"})
        self.assertEqual(result.ambiguous_years, [])
        self.assertEqual(result.rows_by_year[2022]["value"], "5.68304")

    def test_conflicting_values_for_one_year_are_still_ambiguous(self):
        rows = [row(2020, 1, Sex="BOTHSEX", **{"Reporting Type": "N"}), row(2020, 2, Sex="BOTHSEX", **{"Reporting Type": "R"})]
        self.assertEqual(src.select_total_rows(rows).ambiguous_years, [2020])


class FetchWithPinsTests(unittest.TestCase):
    def setUp(self):
        src.reset_guards()
        patcher = mock.patch.object(src.time, "sleep", lambda s: None)
        patcher.start()
        self.addCleanup(patcher.stop)

    def fetch(self, indicator, rows):
        with mock.patch.object(src.requests, "get", return_value=FakeResponse({"data": rows, "totalPages": 1})):
            return src.fetch_un_series("IND", indicator, M49)

    def test_unemployment_now_returns_a_value_and_says_which_group(self):
        series = self.fetch(UNEMP, UNEMPLOYMENT_ROWS)
        self.assertEqual((series.latest.year, series.latest.value), (2024, 4.17))
        self.assertTrue(any("Age = 15+" in w for w in series.warnings))

    def test_material_consumption_total_is_reported_without_a_group_warning(self):
        series = self.fetch(MATERIAL, MATERIAL_ROWS)
        self.assertEqual((series.latest.year, series.latest.value), (2022, 5.68304))
        self.assertFalse(any("specific group" in w for w in series.warnings))


class WorldBankGuardTests(unittest.TestCase):
    def setUp(self):
        src.reset_guards()
        patcher = mock.patch.object(src.time, "sleep", lambda s: None)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_one_failed_world_bank_call_does_not_block_the_next_indicator(self):
        retries = src.sdg_settings.wb_retries + 1
        ok = FakeResponse([{"pages": 1}, [{"indicator": {"value": "x"}, "date": "2020", "value": 1.0}]])
        with mock.patch.object(src.requests, "get", side_effect=[src.requests.Timeout("slow")] * retries + [ok]) as get:
            with self.assertRaises(src.SourceUnavailable):
                src.fetch_wb_series("IND", ELEC)
            self.assertIsNotNone(src.fetch_wb_series("IND", ELEC))  # reached the network, not "left alone"
        self.assertEqual(get.call_count, retries + 1)

    def test_three_failed_calls_in_a_row_leave_the_world_bank_alone(self):
        retries = src.sdg_settings.wb_retries + 1
        with mock.patch.object(src.requests, "get", side_effect=src.requests.Timeout("down")) as get:
            for _ in range(3):
                with self.assertRaises(src.SourceUnavailable):
                    src.fetch_wb_series("IND", ELEC)
            calls_after_three = get.call_count
            with self.assertRaises(src.SourceUnavailable):
                src.fetch_wb_series("IND", ELEC)
        self.assertEqual(calls_after_three, 3 * retries)
        self.assertEqual(get.call_count, calls_after_three)  # the 4th call never touched the network

    def test_un_source_is_still_left_alone_after_one_failure(self):
        with mock.patch.object(src.requests, "get", side_effect=src.requests.Timeout("down")) as get:
            with self.assertRaises(src.SourceUnavailable):
                src.fetch_un_series("IND", UNEMP, M49)
            first = get.call_count
            with self.assertRaises(src.SourceUnavailable):
                src.fetch_un_series("IND", UNEMP, M49)
        self.assertEqual(get.call_count, first)


if __name__ == "__main__":
    unittest.main()
