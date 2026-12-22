"""Tests for caching, fallback and provenance in the SDG data service. Sources are mocked."""
import tempfile
import unittest
from unittest import mock

from app.sdg_data import indicator_map
from app.sdg_data.types import Observation, ObservationSeries
from app.services import sdg_data_service as svc
from app.services import sdg_sources as src

ELEC = "electricity_access"
LITERACY = "literacy_adult"  # World Bank only


def make_series(source=src.UN_SOURCE, code="EG_ACS_ELEC", obs=((2015, 88.2), (2021, 99.5)), key=ELEC):
    return ObservationSeries(
        country_iso3="IND", indicator_key=key, source=source, source_code=code,
        indicator_name="Access to electricity", unit="% of population", source_unit_code=None,
        observations=tuple(Observation(year=y, value=v) for y, v in obs),
        retrieved_at="2026-11-10T00:00:00Z", source_last_updated=None, warnings=(),
    )


class ServiceBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        for target, value in (
            (svc, mock.patch.object(svc, "snapshot_dir", lambda: self.tmp.name)),
            (src, mock.patch.object(src, "fetch_un_series")),
            (src, mock.patch.object(src, "fetch_wb_series")),
            (src, mock.patch.object(src, "fetch_un_goal_tree")),
        ):
            started = value.start()
            self.addCleanup(value.stop)
        self.un, self.wb, self.tree = src.fetch_un_series, src.fetch_wb_series, src.fetch_un_goal_tree
        self.un.return_value = make_series()
        self.wb.return_value = make_series(src.WB_SOURCE, "EG.ELC.ACCS.ZS")
        svc.reset_state()


class SeriesTests(ServiceBase):
    def test_returns_un_series_with_attribution_and_skips_world_bank(self):
        result = svc.get_series("IND", ELEC)
        self.assertEqual(result.status, "available")
        self.assertEqual(result.series.source, src.UN_SOURCE)
        self.assertEqual(result.series.source_code, "EG_ACS_ELEC")
        self.assertEqual([a["source"] for a in result.attempts], ["un"])
        self.wb.assert_not_called()

    def test_second_call_is_served_from_cache(self):
        svc.get_series("IND", ELEC)
        svc.get_series("IND", ELEC)
        self.assertEqual(self.un.call_count, 1)

    def test_lowercase_country_code_shares_the_cache(self):
        svc.get_series("ind", ELEC)
        svc.get_series("IND", ELEC)
        self.assertEqual(self.un.call_count, 1)

    def test_no_data_is_reported_cached_and_never_turned_into_zero(self):
        self.un.return_value = None
        self.wb.return_value = None
        result = svc.get_series("IND", ELEC)
        self.assertEqual(result.status, "no_data")
        self.assertIsNone(result.series)
        self.assertEqual([a["status"] for a in result.attempts], ["no_data", "no_data"])
        svc.get_series("IND", ELEC)
        self.assertEqual((self.un.call_count, self.wb.call_count), (1, 1))

    def test_falls_back_to_world_bank_and_says_so(self):
        self.un.return_value = None
        result = svc.get_series("IND", ELEC)
        self.assertEqual(result.series.source, src.WB_SOURCE)
        joined = " ".join(result.warnings)
        self.assertIn("no data", joined)
        self.assertIn("may differ", joined)

    def test_ambiguous_un_data_falls_back_and_is_recorded(self):
        self.un.side_effect = src.AmbiguousDisaggregation("only sex-split rows")
        result = svc.get_series("IND", ELEC)
        self.assertEqual(result.series.source, src.WB_SOURCE)
        self.assertEqual(result.attempts[0]["status"], "ambiguous_disaggregation")

    def test_country_unknown_to_un_falls_back(self):
        self.un.side_effect = src.UnsupportedCountry("no M49 code")
        self.assertEqual(svc.get_series("IND", ELEC).series.source, src.WB_SOURCE)

    def test_world_bank_only_indicator_never_calls_the_un(self):
        self.wb.return_value = make_series(src.WB_SOURCE, "SE.ADT.LITR.ZS", key=LITERACY)
        result = svc.get_series("IND", LITERACY)
        self.assertEqual(result.status, "available")
        self.un.assert_not_called()

    def test_all_sources_failing_is_an_error_without_invented_values(self):
        self.un.side_effect = src.SourceUnavailable("UN down")
        self.wb.side_effect = src.SourceRateLimited("WB busy", retry_after=30)
        result = svc.get_series("IND", ELEC)
        self.assertEqual(result.status, "error")
        self.assertIsNone(result.series)
        self.assertEqual([a["status"] for a in result.attempts], ["error", "error"])
        self.assertIn("UN down", result.attempts[0]["error"])

    def test_errors_are_not_cached(self):
        self.un.side_effect = src.SourceUnavailable("down")
        self.wb.side_effect = src.SourceUnavailable("down")
        svc.get_series("IND", ELEC)
        self.un.side_effect = None
        self.assertEqual(svc.get_series("IND", ELEC).status, "available")

    def test_stale_memory_copy_is_served_when_a_refresh_fails(self):
        svc.get_series("IND", ELEC)
        self.un.side_effect = src.SourceUnavailable("down")
        result = svc.get_series("IND", ELEC, force_refresh=True)
        self.assertEqual(result.status, "available")
        self.assertTrue(result.stale)
        self.assertTrue(any("older" in w for w in result.warnings))

    def test_disk_snapshot_survives_a_restart(self):
        svc.get_series("IND", ELEC)
        svc.reset_state()  # simulates a restart: memory is gone, the snapshot folder is not
        self.un.side_effect = src.SourceUnavailable("down")
        self.wb.side_effect = src.SourceUnavailable("down")
        result = svc.get_series("IND", ELEC)
        self.assertEqual(result.status, "available")
        self.assertTrue(result.stale)
        self.assertEqual([(o.year, o.value) for o in result.series.observations], [(2015, 88.2), (2021, 99.5)])

    def test_failures_leave_no_snapshot_behind(self):
        self.un.side_effect = src.SourceUnavailable("down")
        self.wb.side_effect = src.SourceUnavailable("down")
        svc.get_series("IND", ELEC)
        svc.reset_state()
        self.assertEqual(svc.get_series("IND", ELEC).status, "error")

    def test_unknown_indicator_and_bad_country_codes_are_rejected_before_any_fetch(self):
        self.assertEqual(svc.get_series("IND", "nope").status, "unsupported_indicator")
        for bad in ("IN", "", "123", None, "INDIA"):
            self.assertEqual(svc.get_series(bad, ELEC).status, "unsupported_country", bad)
        self.un.assert_not_called()
        self.wb.assert_not_called()


class SeriesModelTests(unittest.TestCase):
    def test_latest_and_previous_are_the_two_most_recent_years(self):
        s = make_series(obs=((2000, 1.0), (2010, 2.0), (2020, 3.0)))
        self.assertEqual((s.latest.year, s.previous.year), (2020, 2010))

    def test_single_observation_has_no_previous(self):
        s = make_series(obs=((2020, 3.0),))
        self.assertIsNone(s.previous)

    def test_round_trip_through_json_dict(self):
        s = make_series()
        self.assertEqual(svc.series_from_dict(svc.series_to_dict(s)), s)

    def test_malformed_snapshot_dict_is_rejected(self):
        self.assertIsNone(svc.series_from_dict({"observations": "oops"}))
        self.assertIsNone(svc.series_from_dict(None))


class OfficialGoalTests(ServiceBase):
    TREE = [{"number": 7, "title": "Goal 7", "statement": "Ensure access to affordable energy",
             "targets": [{"code": "7.1", "text": "By 2030, ensure universal access", "indicators": []}]}]

    def test_official_targets_come_from_the_un_and_are_cached(self):
        self.tree.return_value = self.TREE
        first = svc.get_official_goal(7)
        svc.get_official_goal(7)
        self.assertEqual(first.status, "available")
        self.assertEqual(first.goal["targets"][0]["code"], "7.1")
        self.assertEqual(self.tree.call_count, 1)

    def test_unknown_goal_number(self):
        self.tree.return_value = self.TREE
        self.assertEqual(svc.get_official_goal(8).status, "not_found")
        self.assertEqual(svc.get_official_goal(99).status, "not_found")
        self.assertEqual(svc.get_official_goal("7").status, "not_found")

    def test_un_failure_gives_no_invented_targets(self):
        self.tree.side_effect = src.SourceUnavailable("down")
        result = svc.get_official_goal(7)
        self.assertEqual(result.status, "unavailable")
        self.assertIsNone(result.goal)
        self.assertTrue(result.warnings)

    def test_stale_tree_is_used_when_refresh_fails(self):
        self.tree.return_value = self.TREE
        svc.get_official_goal(7)
        self.tree.side_effect = src.SourceUnavailable("down")
        result = svc.get_official_goal(7, force_refresh=True)
        self.assertEqual(result.status, "available")
        self.assertTrue(result.stale)


if __name__ == "__main__":
    unittest.main()
