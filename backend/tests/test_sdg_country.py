"""Tests for the SDG country page (service and HTTP). No network: the data layer is mocked."""
import threading
import unittest
from unittest import mock

try:
    from fastapi.testclient import TestClient
    from app.main import app
    HAVE_FASTAPI = True
except Exception:  # pragma: no cover
    HAVE_FASTAPI = False

from app.sdg_data import indicator_map
from app.sdg_data.types import Observation, ObservationSeries, SeriesResult
from app.services import country_data as cd
from app.services import sdg_country as sc
from app.services import sdg_data_service as ds
from app.services import sdg_sources as src

INDIA = {"id": "IN", "code": "IND", "name": "India"}
BY_KEY = {i.key: i for i in indicator_map.INDICATORS}
LOWER = "unemployment_rate"  # lower_better
HIGHER = "life_expectancy"  # higher_better
CONTEXT = next(i.key for i in indicator_map.INDICATORS if i.direction == "context")
WITH_NOTE = next(i for i in indicator_map.INDICATORS if i.wb_note and i.wb_code)


def ok(key, obs=((2023, 5.0), (2024, 4.0)), source=src.UN_SOURCE, series_warnings=(), result_warnings=(), stale=False):
    series = ObservationSeries(
        country_iso3="IND", indicator_key=key, source=source, source_code="CODE", indicator_name="Source name",
        unit="source unit", source_unit_code=None, observations=tuple(Observation(y, v) for y, v in obs),
        retrieved_at="2026-12-01T00:00:00Z", source_last_updated="2026-11-11", warnings=tuple(series_warnings))
    return SeriesResult(status="available", country_iso3="IND", indicator_key=key, series=series, stale=stale,
                        warnings=list(result_warnings), attempts=[{"source": "un", "sourceName": source, "status": "available", "error": None, "stale": stale}])


def failed(key, status="error", error="HTTP 503"):
    return SeriesResult(status=status, country_iso3="IND", indicator_key=key,
                        warnings=["No source could be reached for this indicator right now; no value is shown."],
                        attempts=[{"source": "un", "sourceName": src.UN_SOURCE, "status": status, "error": error, "stale": False}])


def fake_get(mapping=None, default=None):
    def get_series(iso3, key, **kwargs):
        if mapping and key in mapping:
            return mapping[key]
        return default(key) if default else SeriesResult(status="no_data", country_iso3="IND", indicator_key=key)
    return get_series


def build(mapping=None, default=None, **kwargs):
    with mock.patch.object(ds, "get_series", fake_get(mapping, default)):
        return sc.build_country_sdg(INDIA, **kwargs)


def view(page, key):
    return next(v for v in page["indicators"] if v["key"] == key)


class IndicatorViewTests(unittest.TestCase):
    def test_available_indicator_has_value_year_previous_and_metadata(self):
        v = view(build({LOWER: ok(LOWER)}), LOWER)
        defn = BY_KEY[LOWER]
        self.assertEqual((v["status"], v["value"], v["year"]), ("available", 4.0, 2024))
        self.assertEqual(v["previous"], {"year": 2023, "value": 5.0})
        self.assertEqual(v["source"], src.UN_SOURCE)
        self.assertEqual((v["officialCodes"], v["match"], v["direction"]), (list(defn.official_codes), defn.match, defn.direction))
        self.assertEqual((v["goals"], v["targets"]), (list(defn.goals), list(defn.targets)))
        self.assertEqual(v["unit"], "source unit")

    def test_trend_follows_the_indicators_own_direction(self):
        page = build({LOWER: ok(LOWER, ((2023, 5.0), (2024, 4.0))),
                      HIGHER: ok(HIGHER, ((2023, 72.0), (2024, 71.0)))})
        self.assertEqual((view(page, LOWER)["trend"], view(page, LOWER)["change"]), ("improving", -1.0))
        self.assertEqual(view(page, HIGHER)["trend"], "worsening")

    def test_unchanged_and_missing_previous(self):
        page = build({LOWER: ok(LOWER, ((2023, 5.0), (2024, 5.0))), HIGHER: ok(HIGHER, ((2024, 70.0),))})
        self.assertEqual(view(page, LOWER)["trend"], "unchanged")
        self.assertIsNone(view(page, HIGHER)["previous"])
        self.assertIsNone(view(page, HIGHER)["trend"])
        self.assertIsNone(view(page, HIGHER)["change"])

    def test_no_judgement_for_context_indicators(self):
        v = view(build({CONTEXT: ok(CONTEXT, ((2022, 4.0), (2023, 5.0)))}), CONTEXT)
        self.assertEqual(v["change"], 1.0)
        self.assertIsNone(v["trend"])

    def test_missing_data_is_a_status_never_zero(self):
        page = build({LOWER: failed(LOWER, "error", "HTTP 503"), HIGHER: SeriesResult("no_data", "IND", HIGHER)},
                     default=lambda k: ok(k))
        error_view, none_view = view(page, LOWER), view(page, HIGHER)
        self.assertEqual((error_view["status"], error_view["value"], error_view["error"]), ("error", None, "HTTP 503"))
        self.assertEqual((none_view["status"], none_view["value"], none_view["year"]), ("no_data", None, None))

    def test_series_without_observations_is_no_data(self):
        self.assertEqual(view(build({LOWER: ok(LOWER, obs=())}, default=lambda k: ok(k)), LOWER)["status"], "no_data")

    def test_warnings_are_merged_in_order_without_duplicates(self):
        v = view(build({LOWER: ok(LOWER, result_warnings=["A", "B"], series_warnings=["B", "C"])}), LOWER)
        self.assertEqual(v["warnings"], ["A", "B", "C"])

    def test_stale_flag_is_passed_through(self):
        self.assertTrue(view(build({LOWER: ok(LOWER, stale=True)}), LOWER)["stale"])

    def test_definition_note_only_when_the_world_bank_series_is_used(self):
        wb = view(build({WITH_NOTE.key: ok(WITH_NOTE.key, source=src.WB_SOURCE)}), WITH_NOTE.key)
        un = view(build({WITH_NOTE.key: ok(WITH_NOTE.key, source=src.UN_SOURCE)}), WITH_NOTE.key)
        self.assertEqual(wb["definitionNote"], WITH_NOTE.wb_note)
        self.assertIsNone(un["definitionNote"])

    def test_history_only_when_asked(self):
        mapping = {LOWER: ok(LOWER, ((2021, 6.0), (2022, 5.5), (2023, 5.0)))}
        self.assertNotIn("history", view(build(mapping), LOWER))
        history = view(build(mapping, history=True), LOWER)["history"]
        self.assertEqual([h["year"] for h in history], [2021, 2022, 2023])


class PageTests(unittest.TestCase):
    def test_every_tracked_indicator_is_listed_and_goals_cover_it(self):
        page = build(default=lambda k: ok(k))
        self.assertEqual([v["key"] for v in page["indicators"]], [i.key for i in indicator_map.INDICATORS])
        self.assertEqual(page["country"], {"id": "IN", "code": "IND", "name": "India"})
        listed = {key for g in page["goals"] for key in g["indicators"]}
        self.assertEqual(listed, set(BY_KEY))
        self.assertEqual(page["summary"], {"total": len(BY_KEY), "byStatus": {"available": len(BY_KEY)}})

    def test_goal_filter_keeps_only_related_indicators(self):
        page = build(default=lambda k: ok(k), goal=7)
        expected = {i.key for i in indicator_map.INDICATORS if 7 in i.goals}
        self.assertEqual({v["key"] for v in page["indicators"]}, expected)
        self.assertEqual([g["number"] for g in page["goals"]], [7])
        self.assertEqual(set(page["goals"][0]["indicators"]), expected)

    def test_a_goal_without_tracked_indicators_is_an_empty_page_not_an_error(self):
        only_goal_one = tuple(i for i in indicator_map.INDICATORS if i.goals == (1,))[:1]
        with mock.patch.object(indicator_map, "INDICATORS", only_goal_one):
            page = build(goal=2)
        self.assertEqual(page["indicators"], [])
        self.assertEqual([(g["number"], g["indicators"]) for g in page["goals"]], [(2, [])])

    def test_summary_counts_by_status(self):
        page = build({LOWER: ok(LOWER), HIGHER: ok(HIGHER)})
        self.assertEqual(page["summary"]["byStatus"], {"available": 2, "no_data": len(BY_KEY) - 2})

    def test_one_crashing_indicator_does_not_break_the_page(self):
        def get_series(iso3, key, **kwargs):
            if key == LOWER:
                raise RuntimeError("boom")
            return ok(key)
        with mock.patch.object(ds, "get_series", get_series):
            page = sc.build_country_sdg(INDIA)
        self.assertEqual((view(page, LOWER)["status"], view(page, LOWER)["error"]), ("error", "RuntimeError: boom"))
        self.assertEqual(view(page, HIGHER)["status"], "available")

    def test_everything_failing_raises(self):
        with self.assertRaises(sc.NoSdgData):
            build(default=lambda k: failed(k))

    def test_slow_indicators_become_pending_and_the_rest_are_unaffected(self):
        gate = threading.Event()
        self.addCleanup(gate.set)

        def get_series(iso3, key, **kwargs):
            if key == LOWER:
                gate.wait(5)
            return ok(key)
        with mock.patch.object(ds, "get_series", get_series):
            page = sc.build_country_sdg(INDIA, deadline=0.3)
        self.assertEqual(view(page, LOWER)["status"], "pending")
        self.assertIsNone(view(page, LOWER)["value"])
        self.assertEqual(view(page, HIGHER)["status"], "available")

    def test_everything_still_loading_raises(self):
        gate = threading.Event()
        self.addCleanup(gate.set)

        def get_series(iso3, key, **kwargs):
            gate.wait(5)
            return ok(key)
        with mock.patch.object(ds, "get_series", get_series):
            with self.assertRaises(sc.NoSdgData):
                sc.build_country_sdg(INDIA, deadline=0.05)


@unittest.skipUnless(HAVE_FASTAPI, "fastapi/httpx not installed")
class SdgApiTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)
        lookup = lambda code: INDIA if (code or "").upper() in ("IN", "IND") else None  # noqa: E731
        for p in (mock.patch.object(cd, "find_country", side_effect=lookup),
                  mock.patch.object(ds, "get_series", fake_get(default=lambda k: ok(k)))):
            p.start(); self.addCleanup(p.stop)

    def test_route_is_registered(self):
        self.assertIn("/api/countries/{country_code}/sdg", set(app.openapi()["paths"]))

    def test_country_page_shape(self):
        r = self.client.get("/api/countries/IND/sdg")
        self.assertEqual(r.status_code, 200)
        body = r.json()
        for key in ("country", "goals", "indicators", "summary", "generatedAt"):
            self.assertIn(key, body)
        for key in ("key", "name", "status", "value", "year", "previous", "trend", "source", "warnings", "match", "direction"):
            self.assertIn(key, body["indicators"][0])
        self.assertEqual(self.client.get("/api/countries/in/sdg").json()["country"]["code"], "IND")

    def test_goal_filter_and_history(self):
        body = self.client.get("/api/countries/IND/sdg?goal=7&history=true").json()
        self.assertEqual([g["number"] for g in body["goals"]], [7])
        self.assertIn("history", body["indicators"][0])

    def test_unknown_country_is_404_and_bad_goal_is_422(self):
        self.assertEqual(self.client.get("/api/countries/ZZZ/sdg").status_code, 404)
        for bad in ("0", "18", "abc"):
            self.assertEqual(self.client.get(f"/api/countries/IND/sdg?goal={bad}").status_code, 422)

    def test_502_only_when_nothing_could_be_loaded(self):
        with mock.patch.object(ds, "get_series", fake_get(default=lambda k: failed(k))):
            self.assertEqual(self.client.get("/api/countries/IND/sdg").status_code, 502)


if __name__ == "__main__":
    unittest.main()
