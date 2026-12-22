"""Tests for scripts/check_sdg_sources.py: one bad call must not hide the rest of the report."""
import json
import os
import tempfile
import unittest
from unittest import mock

import scripts.check_sdg_sources as chk
from app.sdg_data.types import Observation, ObservationSeries

src = chk.src


def a_series(country, indicator, source=src.WB_SOURCE):
    return ObservationSeries(
        country_iso3=country, indicator_key=indicator.key, source=source, source_code="X", indicator_name="n",
        unit=indicator.unit, source_unit_code=None, observations=(Observation(2020, 1.0),),
        retrieved_at="2026-11-14T00:00:00Z", source_last_updated=None)


class CoverageScriptTests(unittest.TestCase):
    def run_script(self, un, wb):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        out = os.path.join(tmp.name, "report")
        ok_tree = {"status": "ok", "goalsFound": 17, "totalTargets": 169, "missingGoals": [], "perGoal": {}}
        src.reset_guards()
        with mock.patch.object(src, "fetch_un_series", un), mock.patch.object(src, "fetch_wb_series", wb), \
                mock.patch.object(chk, "check_goal_tree", return_value=ok_tree), \
                mock.patch.object(chk, "check_geo_mapping", return_value=[]):
            report = chk.run(["IND", "NGA"], pause=0, out_prefix=out, log=lambda *a: None)
        with open(out + ".md", encoding="utf-8") as handle:
            markdown = handle.read()
        return report, markdown

    def test_one_transient_failure_does_not_hide_the_other_indicators(self):
        calls = {"n": 0}

        def wb(iso3, indicator):
            src._guards[src.WB_SOURCE].check()  # the real client does this first
            calls["n"] += 1
            if calls["n"] == 1:
                src._guards[src.WB_SOURCE].trip(120)  # the real client trips the cooldown on failure
                raise src.SourceUnavailable("boom")
            return a_series(iso3, indicator)

        report, markdown = self.run_script(lambda i, ind: None, wb)
        statuses = [o["status"] for per in report["indicators"].values() for o in per.get("wb", {}).values()]
        self.assertEqual(statuses.count("unreachable"), 1)
        self.assertGreater(statuses.count("ok"), 10)
        self.assertIn("boom", markdown)

    def test_a_source_that_keeps_failing_is_abandoned_after_five_in_a_row(self):
        calls = {"n": 0}

        def wb(iso3, indicator):
            calls["n"] += 1
            raise src.SourceUnavailable("down")

        report, _ = self.run_script(lambda i, ind: None, wb)
        self.assertEqual(calls["n"], 5)
        statuses = {o["status"] for per in report["indicators"].values() for o in per.get("wb", {}).values()}
        self.assertEqual(statuses, {"unreachable", "skipped"})

    def test_rate_limiting_stops_that_source_immediately(self):
        calls = {"n": 0}

        def un(iso3, indicator):
            calls["n"] += 1
            raise src.SourceRateLimited("slow down", retry_after=60)

        self.run_script(un, lambda i, ind: a_series(i, ind))
        self.assertEqual(calls["n"], 1)

    def test_report_lists_the_reason_for_every_non_working_series(self):
        def un(iso3, indicator):
            raise src.AmbiguousDisaggregation("dimension 'Sex' has values FEMALE, MALE and no total")

        report, markdown = self.run_script(un, lambda i, ind: None)
        self.assertIn("dimension 'Sex' has values FEMALE, MALE and no total", markdown)
        json.dumps(report)  # the JSON report must be serialisable


if __name__ == "__main__":
    unittest.main()
