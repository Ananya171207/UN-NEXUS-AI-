import unittest
from datetime import date

from research.utils.citations import (
    build_citations, marker_ids, normalize_for_match, process_synthesis, quote_in_text, scrub_markers, worse_status,
)
from research.utils.evidence import RetrievedSource
from research.utils.formatting import compose_answer

TODAY = date(2026, 11, 8)


def src(sid, text, *, cat="un_system", published="2025-05-01", org="UNICEF"):
    return RetrievedSource(
        id=sid, url=f"https://www.unicef.org/{sid.lower()}", title=f"Report {sid}", organisation=org, category=cat,
        published_date=published, date_kind="published" if published else None, retrieval="full_text",
        passages=[text], retrieved_at="2026-11-08T00:00:00Z",
    )


SOURCES = {
    "S1": src("S1", "In 2022, an estimated 4.9 million children under age 5 died. UNICEF calls on governments to expand primary health care."),
    "S2": src("S2", "Global spending reached 2,700,000 dollars in the programme.", cat="other", published="2019-01-01", org="Example NGO"),
    "S3": src("S3", "No date appears on this page but it discusses vaccination coverage of 84%.", published=None),
}


def run(raw):
    return process_synthesis(raw, SOURCES, today=TODAY, max_age_years=3)


class MarkerTests(unittest.TestCase):
    def test_marker_ids(self):
        self.assertEqual(marker_ids("A [S1] and B [S2, S3]."), ["S1", "S2", "S3"])

    def test_scrub(self):
        text, removed = scrub_markers("Fact [S1, S9] and other [S8].", {"S1"})
        self.assertEqual((text, removed), ("Fact [S1] and other.", 2))

    def test_quote_matching(self):
        norm = normalize_for_match(SOURCES["S1"].evidence_text)
        self.assertTrue(quote_in_text("an estimated 4.9 million children under age 5 died", norm))
        self.assertTrue(quote_in_text("AN ESTIMATED 4.9 million  children\u2019 under age 5 died", normalize_for_match("an estimated 4.9 million children' under age 5 died")))
        self.assertFalse(quote_in_text("an estimated 5.9 million children under age 5 died", norm))
        self.assertFalse(quote_in_text("short", norm))

    def test_status(self):
        self.assertEqual(worse_status("sufficient", "limited"), "limited")
        self.assertEqual(worse_status("insufficient", "limited"), "insufficient")


class ProcessSynthesisTests(unittest.TestCase):
    def test_summary_required(self):
        with self.assertRaises(ValueError):
            run({"summary": "   "})
        with self.assertRaises(ValueError):
            run("not a dict")  # type: ignore[arg-type]

    def test_invalid_citation_ids_removed(self):
        result, dropped = run({
            "summary": "Mortality fell [S1] but also claims [S99].",
            "findings": [{"text": "Child deaths remain high [S1, S42].", "claim_type": "fact", "citations": ["S1", "S77"]}],
        })
        self.assertEqual(result["summary"], "Mortality fell [S1] but also claims.")
        self.assertEqual(result["findings"][0]["citations"], ["S1"])
        self.assertNotIn("S42", result["findings"][0]["text"])
        self.assertEqual(dropped["invalid_citation_ids"], 3)  # [S99], S42 in text, S77 in list
        self.assertEqual(result["used_source_ids"], ["S1"])

    def test_uncited_fact_dropped_but_interpretation_kept(self):
        result, dropped = run({
            "summary": "Summary [S1].",
            "findings": [
                {"text": "Unsupported assertion.", "claim_type": "fact", "citations": []},
                {"text": "Fabricated source only.", "claim_type": "estimate", "citations": ["S50"]},
                {"text": "My own synthesis.", "claim_type": "interpretation", "citations": []},
            ],
        })
        self.assertEqual([f["text"] for f in result["findings"]], ["My own synthesis."])
        self.assertEqual(dropped["unsupported_findings"], 2)

    def test_statistics_must_appear_in_cited_source(self):
        result, dropped = run({
            "summary": "S [S1].",
            "statistics": [
                {"label": "Under-5 deaths", "value": "4.9 million", "year": 2022, "citations": ["S1"], "claim_type": "estimate"},
                {"label": "Invented", "value": "7.3 million", "citations": ["S1"]},          # number not in evidence
                {"label": "Wrong source", "value": "84%", "citations": ["S1"]},              # number only in S3
                {"label": "No citation", "value": "4.9 million", "citations": []},
                {"label": "No digits", "value": "many", "citations": ["S1"]},
                {"label": "Comma format", "value": "2.7 million", "citations": ["S2"]},      # 2.7 != 2,700,000 -> rejected
                {"label": "Spending", "value": "2,700,000", "year": 2019, "citations": ["S2"]},
            ],
        })
        self.assertEqual([s["label"] for s in result["statistics"]], ["Under-5 deaths", "Spending"])
        self.assertEqual(dropped["unsupported_statistics"], 5)
        self.assertTrue(all(s["verified_in_source"] for s in result["statistics"]))

    def test_outdated_flags(self):
        result, _ = run({
            "summary": "S [S1].",
            "statistics": [
                {"label": "Old", "value": "2,700,000", "year": 2019, "citations": ["S2"]},
                {"label": "New", "value": "4.9 million", "year": 2024, "citations": ["S1"]},
                {"label": "Year unknown, source old", "value": "2,700,000", "citations": ["S2"]},
                {"label": "Year and source date unknown", "value": "84%", "citations": ["S3"]},
            ],
        })
        flags = [s["is_outdated"] for s in result["statistics"]]
        self.assertEqual(flags, [True, False, True, None])

    def test_quote_verification(self):
        result, dropped = run({
            "summary": "S [S1].",
            "findings": [
                {"text": "Deaths.", "claim_type": "fact", "citations": ["S1"], "evidence_quote": "an estimated 4.9 million children under age 5 died"},
                {"text": "Fake quote.", "claim_type": "fact", "citations": ["S1"], "evidence_quote": "this sentence is not in the source at all"},
            ],
        })
        self.assertTrue(result["findings"][0]["quote_verified"])
        self.assertIsNone(result["findings"][1]["evidence_quote"])
        self.assertFalse(result["findings"][1]["quote_verified"])
        self.assertEqual(dropped["unverified_quotes"], 1)
        self.assertEqual(len(result["supporting_excerpts"]["S1"]), 1)

    def test_official_un_position_requires_proof(self):
        quote = "UNICEF calls on governments to expand primary health care"
        base = {"text": "Expand primary care.", "origin": "source_stated", "citations": ["S1"]}
        cases = {
            "proven": ({**base, "stated_as_un_position": True, "evidence_quote": quote}, True),
            "no_quote": ({**base, "stated_as_un_position": True}, False),
            "not_flagged": ({**base, "evidence_quote": quote}, False),
            "inference": ({**base, "origin": "analyst_inference", "stated_as_un_position": True, "evidence_quote": quote}, False),
        }
        for name, (rec, expected) in cases.items():
            result, _ = run({"summary": "S [S1].", "recommendations": [rec]})
            self.assertEqual(result["recommendations"][0]["official_un_position"], expected, name)

    def test_non_un_source_never_official(self):
        rec = {"text": "Spend more.", "origin": "source_stated", "citations": ["S2"], "stated_as_un_position": True,
               "evidence_quote": "Global spending reached 2,700,000 dollars in the programme"}
        result, _ = run({"summary": "S [S2].", "recommendations": [rec]})
        self.assertFalse(result["recommendations"][0]["official_un_position"])
        self.assertTrue(result["recommendations"][0]["quote_verified"])

    def test_source_stated_without_citation_downgraded(self):
        result, dropped = run({"summary": "S [S1].", "recommendations": [{"text": "Do X.", "origin": "source_stated", "citations": []}]})
        self.assertEqual(result["recommendations"][0]["origin"], "analyst_inference")
        self.assertEqual(dropped["recommendations_downgraded"], 1)

    def test_sections_sdgs_and_lists(self):
        result, _ = run({
            "summary": "S [S1].", "sdgs": [3, "13", 99, 3, "x"], "countries_and_regions": ["India", "", 5, "Kenya"],
            "sections": [
                {"kind": "causes", "heading": "Causes", "paragraphs": ["Poverty [S1]."], "citations": ["S1"], "claim_type": "fact"},
                {"kind": "bogus", "heading": "", "paragraphs": ["Uncited claim."], "claim_type": "fact", "citations": []},
                {"kind": "research_gaps", "heading": "Gaps", "paragraphs": ["Little data."], "claim_type": "interpretation"},
            ],
            "related_questions": ["What about Africa?", "Leaked [S1]?"],
        })
        self.assertEqual(result["sdgs"], [3, 13])
        self.assertEqual(result["countries_and_regions"], ["India", "Kenya"])
        self.assertEqual([s["kind"] for s in result["sections"]], ["causes", "research_gaps"])
        self.assertEqual(result["related_questions"], ["What about Africa?"])

    def test_bad_enum_values_fall_back_safely(self):
        result, _ = run({"summary": "S.", "evidence_status": "great", "findings": [{"text": "x", "claim_type": "certain"}]})
        self.assertEqual(result["evidence_status"], "limited")
        self.assertEqual(result["findings"][0]["claim_type"], "interpretation")

    def test_citations_built_from_retrieval_metadata_only(self):
        result, _ = run({
            "summary": "S [S1].",
            "findings": [{"text": "T [S2].", "claim_type": "fact", "citations": ["S2"], "url": "https://evil.example", "title": "Fake"}],
        })
        cites = build_citations(result["used_source_ids"], SOURCES, result["supporting_excerpts"], today=TODAY, max_age=3)
        by_id = {c["id"]: c for c in cites}
        self.assertEqual(set(by_id), {"S1", "S2"})
        self.assertEqual(by_id["S2"]["url"], "https://www.unicef.org/s2")
        self.assertEqual(by_id["S2"]["title"], "Report S2")
        self.assertTrue(by_id["S2"]["is_outdated"])
        self.assertFalse(by_id["S1"]["is_outdated"])

    def test_unknown_date_is_none_not_false(self):
        cites = build_citations(["S3"], SOURCES, {}, today=TODAY, max_age=3)
        self.assertIsNone(cites[0]["is_outdated"])


class ComposeAnswerTests(unittest.TestCase):
    def test_answer_contains_markers_and_references(self):
        result, _ = run({
            "title": "Child mortality", "summary": "Deaths fell [S1].",
            "findings": [{"text": "4.9 million died [S1].", "claim_type": "estimate", "citations": ["S1"]}],
            "statistics": [{"label": "Deaths", "value": "4.9 million", "year": 2022, "citations": ["S1"]}],
            "recommendations": [{"text": "Invest.", "origin": "analyst_inference", "citations": []}],
            "limitations": ["Only one source."],
        })
        cites = build_citations(result["used_source_ids"], SOURCES, result["supporting_excerpts"], today=TODAY, max_age=3)
        text = compose_answer(result, cites)
        for needle in ("Child mortality", "[Estimate]", "Deaths: 4.9 million", "not an official UN position", "[S1] UNICEF (2025-05-01)", "https://www.unicef.org/s1"):
            self.assertIn(needle, text)


if __name__ == "__main__":
    unittest.main()
