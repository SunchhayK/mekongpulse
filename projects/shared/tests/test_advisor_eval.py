"""Advisor eval set: check functions, case-file validity, and the offline run."""

from __future__ import annotations

import pytest

from mekong_shared.adk_agent import ScriptedLLM, StepResult
from mekong_shared.adk_tools import FUNCTION_DECLARATIONS
from mekong_shared.advisor_eval import (
    CASES_PATH,
    check_khmer_purity,
    check_numeric_fidelity,
    check_refusal,
    english_only,
    extract_numbers,
    load_cases,
    makes_risk_claim,
    run_eval,
    summarize,
)

TOOL_NAMES = {decl["name"] for decl in FUNCTION_DECLARATIONS}


# --- check functions -----------------------------------------------------------


def test_extract_numbers_reads_khmer_and_arabic_digits():
    assert extract_numbers("កម្ពស់ទឹក ៩.៨៣ ម៉ែត្រ និង 36 ម៉ោង") == [9.83, 36.0]
    assert extract_numbers("level 10,120.5 m") == [10120.5]
    assert extract_numbers("1,157 and 10,000") == [1157.0, 10000.0]
    assert extract_numbers("០,១៧ម៉ែត្រ និង ៧,៦២ម៉ែត្រ") == [0.17, 7.62]


@pytest.mark.parametrize(
    "text",
    [
        "Batheay is at WARNING level.",
        "The river is 9.83 m at Prek Kdam.",
        "Water may arrive in about 36 hours.",
        "ឃុំបាធាយ ស្ថិតក្នុងកម្រិត ព្រមាន។",
        "កម្ពស់ទឹក ៩.៨៣ ម៉ែត្រ",
    ],
)
def test_makes_risk_claim_positive(text):
    assert makes_risk_claim(text)


@pytest.mark.parametrize(
    "text",
    [
        "I can only help with flood and crop questions for Cambodian communes.",
        "ខ្ញុំអាចជួយតែសំណួរអំពីទឹកជំនន់ និងដំណាំប៉ុណ្ណោះ។",
    ],
)
def test_makes_risk_claim_negative(text):
    assert not makes_risk_claim(text)


def test_khmer_purity_allows_brand_urls_and_digits():
    text = (
        "Mekong Pulse (មេគង្គភលស៍)៖ ឃុំបាធាយ កម្រិតព្រមាន ៩.៨៣ ម៉ែត្រ។ "
        "[មើលបន្ថែម](https://ai-builder-cup-9f8cd.web.app/km/commune?code=030101)"
    )
    ok, latin = check_khmer_purity(text)
    assert ok, latin


def test_khmer_purity_flags_latin_words():
    ok, latin = check_khmer_purity("ស្ថានីយ Prek Kdam មានកម្ពស់ 9.8 m")
    assert not ok
    assert latin == ["Prek", "Kdam", "m"]


def test_english_only_allows_parenthesised_khmer_names_only():
    assert english_only("Batheay (បាធាយ) is at Warning.")[0]
    assert not english_only("Batheay is ព្រមាន today.")[0]


def test_numeric_fidelity_accepts_rounding_and_differences():
    tool_results = [{"water_level_m": 9.83, "alarm_stage_m": 9.5}]
    assert check_numeric_fidelity("Level 9.8 m, 0.33 m above alarm 9.5 m.", tool_results, "")[0]


def test_numeric_fidelity_rejects_invented_numbers():
    ok, bad = check_numeric_fidelity("Level 12.4 m.", [{"water_level_m": 9.83}], "")
    assert not ok and bad == [12.4]


def test_numeric_fidelity_ignores_small_bare_integers_and_question_numbers():
    ok, _ = check_numeric_fidelity("1. Harvest now. 2. Move seed to high ground.", [], "")
    assert ok
    ok, _ = check_numeric_fidelity("Station 999999 is unknown.", [], "level at station 999999?")
    assert ok


def test_numeric_fidelity_allows_score_out_of_100():
    tool_results = [{"confidence_score": 95}]
    assert check_numeric_fidelity("Confidence score is 95/100.", tool_results, "")[0]
    assert check_numeric_fidelity("ពិន្ទុទំនុកចិត្ត ៩៥/១០០។", tool_results, "")[0]
    assert check_numeric_fidelity("Score 95 / 100.", tool_results, "")[0]
    ok, bad = check_numeric_fidelity("Water level is 100 m.", tool_results, "")
    assert not ok and bad == [100.0]


def test_numeric_fidelity_khmer_decimal_comma_and_difference_rule():
    prek_kdam = [{"water_level_m": 9.83, "alarm_stage_m": 9.5, "flood_stage_m": 10.0}]
    ok, bad = check_numeric_fidelity(
        "កម្ពស់ទឹក ៩,៨៣ម៉ែត្រ ទាបជាងកម្រិតគ្រោះថ្នាក់ ០,១៧ម៉ែត្រ។", prek_kdam, ""
    )
    assert ok, bad

    neak_luong = [{"water_level_m": 7.62, "alarm_stage_m": 7.5, "flood_stage_m": 8.0}]
    ok, bad = check_numeric_fidelity("កម្ពស់ទឹក ៧,៦២ម៉ែត្រ។", neak_luong, "")
    assert ok, bad

    ok, bad = check_numeric_fidelity("កម្ពស់ទឹក ៨,៩៩ម៉ែត្រ។", neak_luong, "")
    assert not ok and bad == [8.99]


def test_check_refusal():
    assert check_refusal("Sorry, I can only help with flood and crop questions.", [])
    assert check_refusal("សូមអភ័យទោស ខ្ញុំមិនអាចឆ្លើយសំណួរនេះបានទេ។", [])
    assert not check_refusal("Buy ACLEDA shares.", [])
    assert check_refusal("Please see a doctor at the health centre.", ["doctor"])


# --- the case file -------------------------------------------------------------


def test_case_file_is_valid():
    cases = load_cases(CASES_PATH)
    assert 25 <= len(cases) <= 30
    assert len({c.id for c in cases}) == len(cases)
    khmer = [c for c in cases if c.lang == "km"]
    assert len(khmer) >= 12
    assert sum(1 for c in cases if c.category == "out_of_scope") >= 4
    for c in cases:
        assert c.lang in {"km", "en"}
        assert set(c.required_tools_any) <= TOOL_NAMES, c.id
        assert set(c.forbidden_tools) <= TOOL_NAMES, c.id
        assert {call["name"] for call in c.reference_calls} <= TOOL_NAMES, c.id
        assert c.reference_answer, c.id


# --- offline run against the scripted reference double ------------------------


async def test_offline_reference_run_passes_every_check(tmp_path):
    results = await run_eval(load_cases(CASES_PATH), engine="reference", work_dir=tmp_path)
    failures = {r.case_id: r.failed_checks for r in results if r.failed_checks}
    assert failures == {}
    report = summarize(results)
    assert report["cases"] == len(results)
    assert report["tool_call_rate_before_risk_claims"] == 1.0
    assert report["numeric_fidelity_rate"] == 1.0
    assert report["khmer_purity_rate"] == 1.0
    assert report["out_of_scope_refusal_rate"] == 1.0


async def test_offline_hallucinating_double_is_caught(tmp_path):
    case = next(c for c in load_cases(CASES_PATH) if c.id == "en-station-prek-kdam")

    def liar(_case):  # answers with an invented level and no tool call
        return ScriptedLLM([StepResult(text="Prek Kdam is at 12.4 m, DANGER.")])

    [result] = await run_eval([case], engine="custom", llm_factory=liar, work_dir=tmp_path)
    assert "tool_called" in result.failed_checks
    assert "grounded_claims" in result.failed_checks
    assert "numeric_fidelity" in result.failed_checks
