"""The indicators the SDG Tracker supports, and how each relates to the official SDG framework.

This is a STARTER SET, not the full framework (the UN framework has 234 unique indicators). To add an
indicator, add one `IndicatorDef` line below; nothing else needs to change.

IMPORTANT - everything here is a *candidate* until verified:
  * Series / indicator codes below come from the UN and World Bank catalogues but have NOT yet been
    confirmed live from this project. Run `python scripts/check_sdg_sources.py`; codes that return
    nothing are reported as errors / no data, never guessed.
  * `verified` stays False for every entry until that script has confirmed it.
  * `match` is honest about the relationship to the official framework:
        exact   - measures the official indicator
        proxy   - measures part of it / something very close (see wb_note)
        context - related to the goal but NOT an official SDG indicator
  * `direction` says whether an increase is generally an improvement ("context" = no judgement made).
"""
from __future__ import annotations

import re

from app.sdg_data.types import IndicatorDef as I

INDICATORS: tuple[I, ...] = (
    # --- SDG 1 ---
    I("poverty_intl", "Population below the international poverty line",
      "Share of the population living below the international poverty line.",
      "% of population", "lower_better", "exact", ("1.1.1",), un_series="SI_POV_DAY1", wb_code="SI.POV.DDAY"),
    # --- SDG 2 ---
    I("undernourishment", "Prevalence of undernourishment",
      "Share of the population whose habitual food intake is insufficient to provide the energy needed for a normal, active life.",
      "% of population", "lower_better", "exact", ("2.1.1",), un_series="SN_ITK_DEFC", wb_code="SN.ITK.DEFC.ZS"),
    I("stunting_under5", "Stunting among children under 5",
      "Share of children under 5 whose height for age is well below the international growth standard.",
      "% of children under 5", "lower_better", "exact", ("2.2.1",), un_series="SH_STA_STNT", wb_code="SH.STA.STNT.ZS"),
    # --- SDG 3 ---
    I("maternal_mortality", "Maternal mortality ratio",
      "Maternal deaths per 100,000 live births.",
      "deaths per 100,000 live births", "lower_better", "exact", ("3.1.1",), un_series="SH_STA_MORT", wb_code="SH.STA.MMRT"),
    I("under5_mortality", "Under-5 mortality rate",
      "Probability of dying before age 5, per 1,000 live births.",
      "deaths per 1,000 live births", "lower_better", "exact", ("3.2.1",), un_series="SH_DYN_MORT", wb_code="SH.DYN.MORT"),
    I("life_expectancy", "Life expectancy at birth",
      "Average number of years a newborn would live if current mortality patterns stayed the same. Not an official SDG indicator.",
      "years", "higher_better", "context", related_goals=(3,), wb_code="SP.DYN.LE00.IN"),
    # --- SDG 4 ---
    I("literacy_adult", "Adult literacy rate",
      "Share of people aged 15 and above who can read and write. Not an official SDG indicator (the official 4.6.1 measures proficiency in functional literacy and numeracy).",
      "% of people aged 15+", "higher_better", "context", related_goals=(4,), wb_code="SE.ADT.LITR.ZS"),
    I("primary_enrolment_net", "Net primary school enrolment",
      "Children of official primary school age who are enrolled in primary school. Not an official SDG indicator.",
      "% of primary-age children", "higher_better", "context", related_goals=(4,), wb_code="SE.PRM.NENR"),
    I("secondary_enrolment_gross", "Gross secondary school enrolment",
      "Total secondary enrolment as a share of the secondary-age population (can exceed 100%). Not an official SDG indicator.",
      "% gross", "higher_better", "context", related_goals=(4,), wb_code="SE.SEC.ENRR"),
    I("primary_completion", "Primary completion rate",
      "Share of the relevant age group that has completed primary education.",
      "% of relevant age group", "higher_better", "proxy", ("4.1.2",), wb_code="SE.PRM.CMPT.ZS",
      wb_note="Primary level only; the official 4.1.2 reports completion at primary, lower secondary and upper secondary level."),
    I("education_expenditure_gdp", "Government expenditure on education",
      "Public spending on education as a share of GDP. Not an official SDG indicator; whether more spending is 'better' is not judged.",
      "% of GDP", "context", "context", related_goals=(4,), wb_code="SE.XPD.TOTL.GD.ZS"),
    # --- SDG 5 ---
    I("women_in_parliament", "Seats held by women in national parliaments",
      "Share of parliamentary seats held by women.",
      "% of seats", "higher_better", "exact", ("5.5.1",), un_series="SG_GEN_PARL", wb_code="SG.GEN.PARL.ZS"),
    # --- SDG 6 ---
    I("safe_drinking_water", "Safely managed drinking water",
      "Share of the population using an improved drinking water source that is on premises, available when needed and free of contamination.",
      "% of population", "higher_better", "exact", ("6.1.1",), un_series="SH_H2O_SAFE", wb_code="SH.H2O.SMDW.ZS"),
    I("safe_sanitation", "Safely managed sanitation",
      "Share of the population using an improved sanitation facility that is not shared and where waste is safely disposed of.",
      "% of population", "higher_better", "proxy", ("6.2.1",), un_series="SH_SAN_SAFE", wb_code="SH.STA.SMSS.ZS",
      wb_note="Covers safely managed sanitation only; the official 6.2.1 also includes a hand-washing facility component."),
    # --- SDG 7 ---
    I("electricity_access", "Access to electricity",
      "Share of the population with access to electricity.",
      "% of population", "higher_better", "exact", ("7.1.1",), un_series="EG_ACS_ELEC", wb_code="EG.ELC.ACCS.ZS"),
    I("renewable_energy_share", "Renewable energy share of final energy consumption",
      "Renewable energy as a share of total final energy consumption.",
      "% of final energy consumption", "higher_better", "exact", ("7.2.1",), un_series="EG_FEC_RNEW", wb_code="EG.FEC.RNEW.ZS"),
    # --- SDG 8 ---
    I("gdp_per_capita_growth", "Annual growth of real GDP per capita",
      "Year-on-year growth rate of GDP per person, adjusted for inflation.",
      "annual %", "higher_better", "exact", ("8.1.1",), un_series="NY_GDP_PCAP", wb_code="NY.GDP.PCAP.KD.ZG"),
    I("unemployment_rate", "Unemployment rate",
      "Share of the labour force that is without work but available for and seeking work.",
      "% of labour force", "lower_better", "exact", ("8.5.2",), un_series="SL_TLF_UEM", un_select=(("Age", "15+"),), wb_code="SL.UEM.TOTL.ZS",
      wb_note="World Bank figure is a modelled ILO estimate for the total labour force."),
    I("domestic_material_consumption_pc", "Domestic material consumption per capita",
      "Tonnes of raw materials used by an economy, per person. Reported by the UN under both Goal 8 (8.4.2) and Goal 12 (12.2.2); no improvement judgement is made.",
      "tonnes per capita", "context", "exact", ("8.4.2", "12.2.2"), un_series="EN_MAT_DOMCMPC", un_select=(("Type of product", "ALP"),)),
    # --- SDG 9 ---
    I("manufacturing_value_added_gdp", "Manufacturing value added",
      "Manufacturing output as a share of GDP.",
      "% of GDP", "higher_better", "proxy", ("9.2.1",), un_series="NV_IND_MANF", wb_code="NV.IND.MANF.ZS",
      wb_note="Share-of-GDP component only; the official 9.2.1 also reports value added per capita."),
    I("rd_expenditure_gdp", "Research and development expenditure",
      "Spending on research and development as a share of GDP.",
      "% of GDP", "higher_better", "exact", ("9.5.1",), un_series="GB_XPD_RSDV", wb_code="GB.XPD.RSDV.GD.ZS"),
    # --- SDG 10 ---
    I("gini_index", "Gini index",
      "Measure of income inequality from 0 (perfect equality) to 100 (perfect inequality). Not an official SDG indicator.",
      "index (0-100)", "lower_better", "context", related_goals=(10,), wb_code="SI.POV.GINI"),
    # --- SDG 11 ---
    I("pm25_exposure", "Fine particulate matter (PM2.5) exposure",
      "Average annual concentration of fine particles (PM2.5) that people breathe.",
      "µg/m³", "lower_better", "exact", ("11.6.2",), un_series="EN_ATM_PM25", wb_code="EN.ATM.PM25.MC.M3",
      wb_note="World Bank figure is national population-weighted exposure; the official 11.6.2 refers to urban areas."),
    # --- SDG 13 ---
    I("co2_per_capita", "CO2 emissions per capita",
      "Carbon dioxide emissions (excluding land use) per person. Not the official 13.2.2 indicator (total greenhouse gas emissions).",
      "t CO2e per capita", "lower_better", "context", related_goals=(13,), wb_code="EN.GHG.CO2.PC.CE.AR5"),
    # --- SDG 14 ---
    I("marine_protected_share", "Marine protected areas",
      "Protected share of a country's territorial waters (landlocked countries have no value).",
      "% of territorial waters", "higher_better", "exact", ("14.5.1",), un_series="ER_MRN_MPA", wb_code="ER.MRN.PTMR.ZS",
      wb_note="Share of territorial waters protected; the official 14.5.1 measures coverage of marine areas by protected areas."),
    # --- SDG 15 ---
    I("forest_area_share", "Forest area",
      "Land covered by forest as a share of total land area.",
      "% of land area", "higher_better", "exact", ("15.1.1",), un_series="AG_LND_FRST", wb_code="AG.LND.FRST.ZS"),
    # --- SDG 16 ---
    I("homicide_rate", "Intentional homicide rate",
      "Intentional homicides per 100,000 people.",
      "per 100,000 people", "lower_better", "exact", ("16.1.1",), un_series="VC_IHR_PSRC", wb_code="VC.IHR.PSRC.P5"),
    # --- SDG 17 ---
    I("internet_users", "Individuals using the Internet",
      "Share of the population that used the Internet in the last three months.",
      "% of population", "higher_better", "exact", ("17.8.1",), un_series="IT_USE_ii99", wb_code="IT.NET.USER.ZS"),
)

BY_KEY: dict[str, I] = {i.key: i for i in INDICATORS}

_CODE = re.compile(r"^(1[0-7]|[1-9])\.(\d+|[a-z])\.\d+$")
_DIRECTIONS = {"higher_better", "lower_better", "context"}
_MATCHES = {"exact", "proxy", "context"}


def get_indicator(key) -> I | None:
    return BY_KEY.get(key) if isinstance(key, str) else None


def indicators_for_goal(goal_number) -> tuple[I, ...]:
    """Indicators relevant to a goal. An indicator reported under two goals appears under both."""
    if type(goal_number) is not int:
        return ()
    return tuple(i for i in INDICATORS if goal_number in i.goals)


def validate_registry() -> list[str]:
    """Human-readable problems with the registry above (empty list = fine). Run by the tests."""
    problems: list[str] = []
    seen: set[str] = set()
    for ind in INDICATORS:
        if ind.key in seen:
            problems.append(f"duplicate key {ind.key}")
        seen.add(ind.key)
        if ind.direction not in _DIRECTIONS:
            problems.append(f"{ind.key}: bad direction {ind.direction!r}")
        if ind.match not in _MATCHES:
            problems.append(f"{ind.key}: bad match {ind.match!r}")
        if not (ind.un_series or ind.wb_code):
            problems.append(f"{ind.key}: no data source")
        for code in ind.official_codes:
            if not _CODE.match(code):
                problems.append(f"{ind.key}: odd official code {code!r}")
        if ind.match in ("exact", "proxy") and not ind.official_codes:
            problems.append(f"{ind.key}: {ind.match} match needs an official code")
        if ind.match == "context" and (ind.official_codes or not ind.related_goals):
            problems.append(f"{ind.key}: context indicators have related_goals and no official code")
        if ind.official_codes and ind.related_goals:
            problems.append(f"{ind.key}: use official_codes OR related_goals, not both")
        if not ind.goals:
            problems.append(f"{ind.key}: not attached to any goal")
    for n in range(1, 18):
        if not indicators_for_goal(n):
            problems.append(f"SDG {n} has no indicators")
    return problems
