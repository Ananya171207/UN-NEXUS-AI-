"""Tests for the SDG metadata (goals + indicator registry). No network, no FastAPI."""
import re
import unittest

from app.sdg_data import goals, indicator_map

OFFICIAL_SHORT_NAMES = [
    "No Poverty", "Zero Hunger", "Good Health and Well-being", "Quality Education",
    "Gender Equality", "Clean Water and Sanitation", "Affordable and Clean Energy",
    "Decent Work and Economic Growth", "Industry, Innovation and Infrastructure",
    "Reduced Inequalities", "Sustainable Cities and Communities",
    "Responsible Consumption and Production", "Climate Action", "Life Below Water",
    "Life on Land", "Peace, Justice and Strong Institutions", "Partnerships for the Goals",
]


class GoalsTests(unittest.TestCase):
    def test_all_17_goals_in_order_with_official_names(self):
        self.assertEqual([g.number for g in goals.GOALS], list(range(1, 18)))
        self.assertEqual([g.name for g in goals.GOALS], OFFICIAL_SHORT_NAMES)

    def test_every_goal_has_statement_and_hex_colour(self):
        for g in goals.GOALS:
            self.assertTrue(g.statement.strip(), g.number)
            self.assertRegex(g.colour, r"^#[0-9A-F]{6}$")

    def test_goal_colours_are_unique(self):
        self.assertEqual(len({g.colour for g in goals.GOALS}), 17)

    def test_get_goal_and_invalid_numbers(self):
        self.assertEqual(goals.get_goal(4).name, "Quality Education")
        for bad in (0, 18, -1, None, "4", 4.0):
            self.assertIsNone(goals.get_goal(bad), bad)


class IndicatorRegistryTests(unittest.TestCase):
    def test_registry_passes_its_own_validation(self):
        self.assertEqual(indicator_map.validate_registry(), [])

    def test_keys_are_unique(self):
        keys = [i.key for i in indicator_map.INDICATORS]
        self.assertEqual(len(keys), len(set(keys)))

    def test_every_goal_has_at_least_one_indicator(self):
        for n in range(1, 18):
            self.assertTrue(indicator_map.indicators_for_goal(n), f"SDG {n} has no indicators")

    def test_official_codes_look_official(self):
        pattern = re.compile(r"^(1[0-7]|[1-9])\.(\d+|[a-z])\.\d+$")
        for ind in indicator_map.INDICATORS:
            for code in ind.official_codes:
                self.assertRegex(code, pattern)

    def test_indicator_listed_under_two_goals_when_code_repeats(self):
        # 8.4.2 and 12.2.2 are the same official indicator reported under two goals
        dmc = indicator_map.get_indicator("domestic_material_consumption_pc")
        self.assertEqual(dmc.official_codes, ("8.4.2", "12.2.2"))
        self.assertEqual(dmc.goals, (8, 12))
        self.assertIn(dmc, indicator_map.indicators_for_goal(8))
        self.assertIn(dmc, indicator_map.indicators_for_goal(12))

    def test_context_indicators_are_not_presented_as_official(self):
        for ind in indicator_map.INDICATORS:
            if ind.match == "context":
                self.assertEqual(ind.official_codes, (), ind.key)
                self.assertTrue(ind.related_goals, ind.key)

    def test_every_indicator_has_a_source_and_valid_direction(self):
        for ind in indicator_map.INDICATORS:
            self.assertTrue(ind.un_series or ind.wb_code, ind.key)
            self.assertIn(ind.direction, ("higher_better", "lower_better", "context"))

    def test_nothing_is_marked_verified_until_the_coverage_script_has_run(self):
        self.assertFalse([i.key for i in indicator_map.INDICATORS if i.verified])

    def test_lookup_helpers(self):
        self.assertEqual(indicator_map.get_indicator("electricity_access").official_codes, ("7.1.1",))
        self.assertIsNone(indicator_map.get_indicator("nope"))
        self.assertEqual(indicator_map.indicators_for_goal(99), ())

    def test_sdg4_covers_the_examples_in_the_brief(self):
        keys = {i.key for i in indicator_map.indicators_for_goal(4)}
        for expected in ("literacy_adult", "primary_enrolment_net", "secondary_enrolment_gross",
                         "primary_completion", "education_expenditure_gdp"):
            self.assertIn(expected, keys)


# Series codes the UN API itself listed for each official indicator ("Indicator/{code}/Series/List"),
# captured on the project owner's machine on 2026-11-14.
UN_LISTED = {
    "1.1.1": {"SI_POV_DAY1", "SI_POV_EMP1"}, "2.1.1": {"SN_ITK_DEFC", "SN_ITK_DEFCN"},
    "2.2.1": {"SH_STA_STNT", "SH_STA_STNTN"}, "3.1.1": {"SH_STA_MORT"},
    "3.2.1": {"SH_DYN_IMRT", "SH_DYN_IMRTN", "SH_DYN_MORT", "SH_DYN_MORTN"}, "4.1.2": {"SE_TOT_CPLR"},
    "5.5.1": {"SG_GEN_LOCGELS", "SG_GEN_PARL", "SG_GEN_PARLN", "SG_GEN_PARLNT"}, "6.1.1": {"SH_H2O_SAFE"},
    "6.2.1": {"SH_SAN_DEFECT", "SH_SAN_HNDWSH", "SH_SAN_SAFE"}, "7.1.1": {"EG_ACS_ELEC"}, "7.2.1": {"EG_FEC_RNEW"},
    "8.1.1": {"NY_GDP_PCAP"}, "8.4.2": {"EN_MAT_DOMCMPC", "EN_MAT_DOMCMPG", "EN_MAT_DOMCMPT"},
    "8.5.2": {"SL_TLF_UEM", "SL_TLF_UEMDIS", "SL_TLF_UEMDIS_19ICLS", "SL_TLF_UEM_19ICLS"},
    "9.2.1": {"NV_IND_MANF", "NV_IND_MANFPC", "NV_IND_MANF_CD"}, "9.5.1": {"GB_XPD_RSDV"}, "11.6.2": {"EN_ATM_PM25"},
    "14.5.1": {"ER_MRN_MPA"}, "15.1.1": {"AG_LND_FRST", "AG_LND_FRSTN", "AG_LND_TOTL"},
    "16.1.1": {"VC_IHR_PSRC", "VC_IHR_PSRCN"}, "17.8.1": {"IT_USE_ii99"},
}


class UnSeriesEvidenceTests(unittest.TestCase):
    def test_every_un_series_is_one_the_un_lists_for_that_official_indicator(self):
        checked = 0
        for ind in indicator_map.INDICATORS:
            if not ind.un_series:
                continue
            listed = set().union(*(UN_LISTED.get(code, set()) for code in ind.official_codes))
            if listed:
                self.assertIn(ind.un_series, listed, ind.key)
                checked += 1
        self.assertGreaterEqual(checked, 18)

    def test_maternal_mortality_and_marine_protection_use_the_listed_series(self):
        self.assertEqual(indicator_map.get_indicator("maternal_mortality").un_series, "SH_STA_MORT")
        self.assertEqual(indicator_map.get_indicator("marine_protected_share").un_series, "ER_MRN_MPA")


if __name__ == "__main__":
    unittest.main()
