"""Tests for the SDG source clients. All network calls are mocked; no FastAPI needed."""
from dataclasses import replace
import unittest
from unittest import mock

from app.sdg_data import indicator_map
from app.services import sdg_sources as src

try:
    import pycountry  # noqa: F401
    HAVE_PYCOUNTRY = True
except ImportError:
    HAVE_PYCOUNTRY = False

BAD_JSON = object()


class FakeResponse:
    def __init__(self, payload=None, status=200, headers=None):
        self._payload, self.status_code, self.headers = payload, status, headers or {}

    def json(self):
        if self._payload is BAD_JSON:
            raise ValueError("not json")
        return self._payload


def un_row(year, value, dims=None, attrs=None, time_detail=None):
    return {
        "series": "EG_ACS_ELEC", "seriesDescription": "Access to electricity",
        "geoAreaCode": "356", "geoAreaName": "India",
        "timePeriodStart": year, "time_detail": time_detail or str(year), "value": str(value),
        "dimensions": dims if dims is not None else {},
        "attributes": {"Units": "PERCENT", "Reporting Type": "G", **(attrs or {})},
    }


def un_page(rows, page=1, pages=1):
    return {"pageNumber": page, "totalPages": pages, "totalElements": len(rows), "data": rows}


def wb_rec(year, value):
    return {"indicator": {"id": "EG.ELC.ACCS.ZS", "value": "Access to electricity (% of population)"},
            "country": {"id": "IN", "value": "India"}, "countryiso3code": "IND",
            "date": str(year), "value": value, "unit": "", "obs_status": "", "decimal": 1}


ELEC = indicator_map.get_indicator("electricity_access")
M49 = lambda iso3: "356"  # noqa: E731  (stand-in for the pycountry lookup)


class Base(unittest.TestCase):
    def setUp(self):
        src.reset_guards()
        patcher = mock.patch.object(src.time, "sleep", lambda s: None)
        patcher.start()
        self.addCleanup(patcher.stop)

    def patch_get(self, *responses):
        patcher = mock.patch.object(src.requests, "get", side_effect=list(responses))
        self.get = patcher.start()
        self.addCleanup(patcher.stop)


class ParseValueTests(unittest.TestCase):
    def test_numbers_parse(self):
        self.assertEqual(src.parse_value("12.5"), 12.5)
        self.assertEqual(src.parse_value(7), 7.0)
        self.assertEqual(src.parse_value(" 0 "), 0.0)  # a real zero stays a real zero

    def test_bounds_blanks_and_non_finite_are_not_numbers(self):
        for raw in ("<0.1", ">99", "", None, "NaN", "inf", "-inf", "abc", True, float("nan")):
            self.assertIsNone(src.parse_value(raw), raw)


class SelectTotalRowsTests(unittest.TestCase):
    TOTAL = {"Age": "ALLAGE", "Sex": "BOTHSEX", "Location": "ALLAREA"}

    def test_keeps_totals_and_drops_disaggregated_rows(self):
        rows = [un_row(2020, 90, self.TOTAL), un_row(2020, 95, {"Sex": "FEMALE"}), un_row(2020, 85, {"Sex": "MALE"})]
        result = src.select_total_rows(rows)
        self.assertEqual(list(result.rows_by_year), [2020])
        self.assertEqual(result.rows_by_year[2020]["value"], "90")
        self.assertEqual(result.disaggregated_dropped, 2)

    def test_row_without_dimensions_counts_as_total(self):
        self.assertEqual(list(src.select_total_rows([un_row(2019, 1)]).rows_by_year), [2019])

    def test_prefers_global_reporting_type_when_two_totals_clash(self):
        rows = [un_row(2020, 1, attrs={"Reporting Type": "N"}), un_row(2020, 2, attrs={"Reporting Type": "G"})]
        result = src.select_total_rows(rows)
        self.assertEqual(result.rows_by_year[2020]["value"], "2")
        self.assertEqual(result.ambiguous_years, [])

    def test_unresolvable_clash_is_flagged_not_guessed(self):
        rows = [un_row(2020, 1, attrs={"Reporting Type": "N"}), un_row(2020, 2, attrs={"Reporting Type": "N"})]
        result = src.select_total_rows(rows)
        self.assertEqual(result.ambiguous_years, [2020])
        self.assertNotIn(2020, result.rows_by_year)

    def test_only_disaggregated_data_gives_no_totals(self):
        result = src.select_total_rows([un_row(2020, 5, {"Sex": "FEMALE"}), un_row(2020, 6, {"Sex": "MALE"})])
        self.assertEqual(result.rows_by_year, {})
        self.assertEqual(result.disaggregated_dropped, 2)
        self.assertEqual(result.unresolved_dimensions, {"Sex": ["FEMALE", "MALE"]})


class UnClientTests(Base):
    def test_happy_path_keeps_provenance_and_sorts_by_year(self):
        self.patch_get(FakeResponse(un_page([un_row(2021, 99.5), un_row(2015, 88.2)])))
        series = src.fetch_un_series("IND", ELEC, m49_resolver=M49)
        self.assertEqual([(o.year, o.value) for o in series.observations], [(2015, 88.2), (2021, 99.5)])
        self.assertEqual(series.source, src.UN_SOURCE)
        self.assertEqual(series.source_code, "EG_ACS_ELEC")
        self.assertEqual(series.unit, ELEC.unit)
        self.assertEqual(series.source_unit_code, "PERCENT")
        self.assertEqual(series.country_iso3, "IND")
        params = self.get.call_args.kwargs["params"]
        self.assertEqual((params["seriesCode"], params["areaCode"]), ("EG_ACS_ELEC", "356"))

    def test_censored_values_are_skipped_and_reported(self):
        self.patch_get(FakeResponse(un_page([un_row(2019, "<0.1"), un_row(2020, 3.0)])))
        series = src.fetch_un_series("IND", ELEC, m49_resolver=M49)
        self.assertEqual([o.year for o in series.observations], [2020])
        self.assertTrue(any("not converted" in w for w in series.warnings))

    def test_non_calendar_reference_period_is_kept_as_a_note(self):
        self.patch_get(FakeResponse(un_page([un_row(2015, 50, time_detail="2015/16")])))
        obs = src.fetch_un_series("IND", ELEC, m49_resolver=M49).observations[0]
        self.assertEqual(obs.year, 2015)
        self.assertIn("2015/16", obs.note)

    def test_implausible_years_and_nan_are_dropped(self):
        self.patch_get(FakeResponse(un_page([un_row(1800, 1), un_row(2999, 1), un_row(2020, "NaN"), un_row(2018, 4)])))
        series = src.fetch_un_series("IND", ELEC, m49_resolver=M49)
        self.assertEqual([o.year for o in series.observations], [2018])

    def test_no_data_returns_none_not_zero(self):
        self.patch_get(FakeResponse(un_page([])))
        self.assertIsNone(src.fetch_un_series("IND", ELEC, m49_resolver=M49))

    def test_only_disaggregated_data_raises_ambiguous(self):
        self.patch_get(FakeResponse(un_page([un_row(2020, 5, {"Sex": "FEMALE"}), un_row(2020, 6, {"Sex": "MALE"})])))
        with self.assertRaises(src.AmbiguousDisaggregation) as ctx:
            src.fetch_un_series("IND", ELEC, m49_resolver=M49)
        self.assertIn("Sex", str(ctx.exception))

    def test_unexpected_payload_shape_is_an_error(self):
        self.patch_get(FakeResponse(["not", "a", "dict"]))
        with self.assertRaises(src.SourceError):
            src.fetch_un_series("IND", ELEC, m49_resolver=M49)

    def test_country_without_m49_code_never_hits_the_network(self):
        self.patch_get()
        with self.assertRaises(src.UnsupportedCountry):
            src.fetch_un_series("XXX", ELEC, m49_resolver=lambda iso3: None)
        self.get.assert_not_called()

    def test_follows_pagination(self):
        self.patch_get(FakeResponse(un_page([un_row(2010, 1)], 1, 2)), FakeResponse(un_page([un_row(2011, 2)], 2, 2)))
        series = src.fetch_un_series("IND", ELEC, m49_resolver=M49)
        self.assertEqual([o.year for o in series.observations], [2010, 2011])
        self.assertEqual(self.get.call_count, 2)

    def test_indicator_without_un_series_is_rejected(self):
        with self.assertRaises(src.SourceError):
            src.fetch_un_series("IND", indicator_map.get_indicator("literacy_adult"), m49_resolver=M49)


def real_row(series, year, value, dims, units):
    """Row layout exactly as the live UN API returned it (note: 'Reporting Type' is a DIMENSION, year is a float)."""
    return {"series": series, "geoAreaCode": "356", "timePeriodStart": float(year), "time_detail": None, "value": value,
            "dimensions": {**dims, "Reporting Type": "G"}, "attributes": {"Nature": "M", "Units": units}}


class RealResponseShapeTests(Base):
    def test_all_area_total_is_picked_when_reporting_type_is_a_dimension(self):
        rows = []
        for year, (total, rural, urban) in {2000: ("60.3", "49.2", "90.0"), 2001: ("61.0", "50.0", "91.0")}.items():
            rows += [real_row("EG_ACS_ELEC", year, total, {"Location": "ALLAREA"}, "PERCENT"),
                     real_row("EG_ACS_ELEC", year, rural, {"Location": "RURAL"}, "PERCENT"),
                     real_row("EG_ACS_ELEC", year, urban, {"Location": "URBAN"}, "PERCENT")]
        self.patch_get(FakeResponse(un_page(rows)))
        series = src.fetch_un_series("IND", ELEC, m49_resolver=M49)
        self.assertEqual([(o.year, o.value) for o in series.observations], [(2000, 60.3), (2001, 61.0)])
        self.assertEqual(series.source_unit_code, "PERCENT")

    def test_fixed_age_group_is_kept_and_stated_in_the_warnings(self):
        rows = [real_row("SH_DYN_MORT", 2000, v, {"Age": "<5Y", "Sex": sex}, "PER_1000_LIVE_BIRTHS")
                for sex, v in (("BOTHSEX", "91.78"), ("FEMALE", "96.76"), ("MALE", "87.2"))]
        self.patch_get(FakeResponse(un_page(rows)))
        series = src.fetch_un_series("IND", indicator_map.get_indicator("under5_mortality"), m49_resolver=M49)
        self.assertEqual([(o.year, o.value) for o in series.observations], [(2000, 91.78)])
        self.assertTrue(any("Age = <5Y" in w for w in series.warnings), series.warnings)

    def test_dimension_with_no_total_names_the_dimension_and_its_values(self):
        rows = [real_row("SE_TOT_CPLR", 2020, "90", {"Education level": level}, "PERCENT") for level in ("PRIMAR", "LOWSEC")]
        self.patch_get(FakeResponse(un_page(rows)))
        with self.assertRaises(src.AmbiguousDisaggregation) as ctx:
            src.fetch_un_series("IND", replace(ELEC, un_series="SE_TOT_CPLR"), m49_resolver=M49)
        self.assertIn("Education level", str(ctx.exception))
        self.assertIn("PRIMAR", str(ctx.exception))

    def test_global_reporting_type_dimension_wins_a_clash(self):
        rows = [{**real_row("X", 2020, "1", {}, "PERCENT"), "dimensions": {"Reporting Type": "N"}},
                {**real_row("X", 2020, "2", {}, "PERCENT"), "dimensions": {"Reporting Type": "G"}}]
        self.assertEqual(src.select_total_rows(rows).rows_by_year[2020]["value"], "2")


class WorldBankClientTests(Base):
    META = {"page": 1, "pages": 1, "lastupdated": "2026-10-08"}

    def test_happy_path_drops_nulls_and_sorts(self):
        self.patch_get(FakeResponse([self.META, [wb_rec(2022, 99.0), wb_rec(2021, None), wb_rec(2010, 75.5)]]))
        series = src.fetch_wb_series("IND", ELEC)
        self.assertEqual([(o.year, o.value) for o in series.observations], [(2010, 75.5), (2022, 99.0)])
        self.assertEqual(series.source, src.WB_SOURCE)
        self.assertEqual(series.source_code, "EG.ELC.ACCS.ZS")
        self.assertEqual(series.indicator_name, "Access to electricity (% of population)")
        self.assertEqual(series.source_last_updated, "2026-10-08")
        self.assertIn("/country/IND/indicator/EG.ELC.ACCS.ZS", self.get.call_args.args[0])

    def test_all_null_or_missing_records_mean_no_data(self):
        self.patch_get(FakeResponse([self.META, [wb_rec(2020, None)]]), FakeResponse([self.META, None]))
        self.assertIsNone(src.fetch_wb_series("IND", ELEC))
        self.assertIsNone(src.fetch_wb_series("IND", ELEC))

    def test_error_message_payload_is_an_error(self):
        self.patch_get(FakeResponse([{"message": [{"id": "120", "key": "Invalid value", "value": "bad"}]}]))
        with self.assertRaises(src.SourceError):
            src.fetch_wb_series("IND", ELEC)

    def test_indicator_without_wb_code_is_rejected(self):
        with self.assertRaises(src.SourceError):
            src.fetch_wb_series("IND", indicator_map.get_indicator("domestic_material_consumption_pc"))


class HttpBehaviourTests(Base):
    OK = FakeResponse([{"pages": 1}, [wb_rec(2020, 1.0)]])

    def test_rate_limit_is_reported_and_source_is_left_alone_afterwards(self):
        self.patch_get(FakeResponse(None, 429, {"Retry-After": "30"}))
        with self.assertRaises(src.SourceRateLimited) as ctx:
            src.fetch_wb_series("IND", ELEC)
        self.assertEqual(ctx.exception.retry_after, 30)
        with self.assertRaises(src.SourceUnavailable):
            src.fetch_wb_series("IND", ELEC)
        self.assertEqual(self.get.call_count, 1)  # the second call never touched the network

    def test_server_errors_are_retried_then_reported(self):
        self.patch_get(*[FakeResponse(None, 503)] * (src.sdg_settings.wb_retries + 1))
        with self.assertRaises(src.SourceUnavailable):
            src.fetch_wb_series("IND", ELEC)
        self.assertEqual(self.get.call_count, src.sdg_settings.wb_retries + 1)

    def test_transient_failure_then_success(self):
        self.patch_get(FakeResponse(None, 502), self.OK)
        self.assertIsNotNone(src.fetch_wb_series("IND", ELEC))

    def test_timeouts_are_retried_then_reported(self):
        patcher = mock.patch.object(src.requests, "get", side_effect=src.requests.Timeout("slow"))
        get = patcher.start()
        self.addCleanup(patcher.stop)
        with self.assertRaises(src.SourceUnavailable):
            src.fetch_wb_series("IND", ELEC)
        self.assertEqual(get.call_count, src.sdg_settings.wb_retries + 1)

    def test_client_errors_are_not_retried(self):
        self.patch_get(FakeResponse(None, 404))
        with self.assertRaises(src.SourceError):
            src.fetch_wb_series("IND", ELEC)
        self.assertEqual(self.get.call_count, 1)

    def test_invalid_json_is_an_error(self):
        self.patch_get(FakeResponse(BAD_JSON))
        with self.assertRaises(src.SourceError):
            src.fetch_wb_series("IND", ELEC)

    def test_user_agent_header_is_sent(self):
        self.patch_get(self.OK)
        src.fetch_wb_series("IND", ELEC)
        self.assertIn("User-Agent", self.get.call_args.kwargs["headers"])


class GoalTreeTests(Base):
    PAYLOAD = [{
        "code": "7", "title": "Goal 7", "description": "Ensure access to affordable energy",
        "targets": [{"code": "7.1", "description": "By 2030, ensure universal access", "indicators": [
            {"code": "7.1.1", "description": "Proportion of population with access to electricity", "tier": "1"}]},
            {"description": "no code, skipped"}],
    }, {"title": "no code, skipped"}]

    def test_normalises_official_targets_and_indicators(self):
        self.patch_get(FakeResponse(self.PAYLOAD))
        tree = src.fetch_un_goal_tree()
        self.assertEqual([g["number"] for g in tree], [7])
        target = tree[0]["targets"][0]
        self.assertEqual((target["code"], target["text"]), ("7.1", "By 2030, ensure universal access"))
        self.assertEqual(target["indicators"][0]["code"], "7.1.1")
        self.assertEqual(len(tree[0]["targets"]), 1)

    def test_wrong_shape_is_an_error(self):
        self.patch_get(FakeResponse({"oops": 1}))
        with self.assertRaises(src.SourceError):
            src.fetch_un_goal_tree()


class IsoToM49Tests(unittest.TestCase):
    def test_bad_input_is_none_without_needing_a_lookup(self):
        for bad in (None, "", "IN", "INDIA", "12A"):
            self.assertIsNone(src.iso3_to_m49(bad))

    @unittest.skipUnless(HAVE_PYCOUNTRY, "pycountry is not installed in this environment")
    def test_known_countries(self):
        self.assertEqual(src.iso3_to_m49("IND"), "356")
        self.assertEqual(src.iso3_to_m49("ind"), "356")
        self.assertIsNone(src.iso3_to_m49("XXX"))


if __name__ == "__main__":
    unittest.main()
