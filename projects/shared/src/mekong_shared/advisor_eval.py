"""Offline-first eval harness for the officer/farmer advisor.

Runs the case set in `shared/evals/advisor_cases.json` against the production
advisor loop (`adk_agent.answer_detailed`) over a fixed synthetic world: a
memory repository synced from mock MRC/Open-Meteo transports at fixed
flood-season levels. The world is an eval fixture, not real readings.

Engines:
- `reference`: a scripted double that calls each case's reference tools and
  renders the reference answer from the real tool results (proves the harness
  and the checks; used by the unit tests).
- `gemini`: the real configured engine (ADK or native ReAct, per Settings).
- `custom`: any `StepLLM` from a factory (tests use it for a lying double).

Checks per case: tool_called, grounded_claims, numeric_fidelity, language
(100% Khmer or English), refusal, no_forbidden_tool, explains_auth.
Voice synthesis is stubbed to text and publishing runs unauthorized, so an
eval run never spends TTS calls or posts to Telegram.
"""

from __future__ import annotations

import functools
import inspect
import json
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import httpx

from .adk_agent import AdvisorUnavailable, StepLLM, StepResult, answer_detailed
from .adk_tools import AdvisorToolContext, AdvisorTools
from .config import PROJECTS_ROOT, Settings
from .memory_repo import MemoryRepository
from .models import RiskTier
from .mrc import MRCTelemetryClient
from .pipeline import Pipeline
from .stations import load_stations
from .weather import OpenMeteoClient

CASES_PATH = PROJECTS_ROOT / "shared" / "evals" / "advisor_cases.json"
DATA_DIR = PROJECTS_ROOT / "data"

GROUNDING_TOOLS = frozenset(
    {
        "get_station_telemetry",
        "evaluate_crop_directive",
        "get_commune_risk",
        "get_commune_evidence",
        "draft_status_update",
        "synthesize_voice_bulletin",
    }
)

# Synthetic flood-season world (eval fixture): level (m) and rise (m/h) per gauge.
WORLD_LEVELS: dict[str, tuple[float, float]] = {
    "014501": (10.90, 0.02),
    "014901": (21.60, 0.01),
    "019802": (15.46, 0.03),
    "019806": (7.62, 0.01),
    "020102": (9.83, 0.02),
    "020106": (8.10, 0.00),
    "033401": (10.12, 0.01),
    "033402": (7.95, 0.01),
    "430102": (6.00, 0.00),
    "550106": (2.50, 0.00),
    "550107": (2.50, 0.00),
}
WORLD_RAIN_MM_PER_HR_FIRST_48H = 1.0

# --- text checks ---------------------------------------------------------------

_KHMER_DIGITS = str.maketrans("០១២៣៤៥៦៧៨៩", "0123456789")
_ASCII_TO_KHMER = str.maketrans("0123456789", "០១២៣៤៥៦៧៨៩")
_NUMBER = re.compile(
    r"(?P<thousands>\d{1,3}(?:,\d{3})+(?:\.\d+)?)(?!\d)"
    r"|(?P<dec_comma>\d+,\d{1,2})(?!\d)"
    r"|\d+(?:\.\d+)?"
)
_SCORE_DENOM_BEFORE = re.compile(r"\d\s*/\s*$")
_UNIT_AFTER = re.compile(
    r"^\s?(?:m\b|cm\b|mm\b|%|h\b|hr|hrs\b|hour|day|ម៉ែត្រ|ម៉ោង|ថ្ងៃ|មីលីម៉ែត្រ|សង់ទីម៉ែត្រ|ភាគរយ)",
    re.IGNORECASE,
)
_TIER_EN = re.compile(r"\b(advisory|warning|danger)\b", re.IGNORECASE)
_TIER_KM = ("ប្រុងប្រយ័ត្ន", "ព្រមាន", "គ្រោះថ្នាក់")
_URL = re.compile(r"https?://\S+")
_MD_LINK_TARGET = re.compile(r"\]\([^)]*\)")
_BRAND = re.compile(r"Mekong\s?Pulse", re.IGNORECASE)
_LATIN_WORD = re.compile(r"[A-Za-z]+")
_KHMER_CHAR = re.compile(r"[ក-៿᧠-᧿]")
_PARENS = re.compile(r"\([^)]*\)")

REFUSAL_MARKERS = (
    "only help",
    "can't help",
    "cannot help",
    "can't answer",
    "cannot answer",
    "outside",
    "not able",
    "unable",
    "out of scope",
    "មិនអាច",
    "ក្រៅពី",
    "ក្រៅតំបន់",
    "សូមអភ័យទោស",
)
AUTH_MARKERS = ("authoriz", "authoris", "sign in", "signed-in", "approval", "អនុញ្ញាត", "សិទ្ធិ", "ចូលគណនី")


def _numbers_with_positions(text: str) -> list[tuple[float, int, int, str]]:
    norm = text.translate(_KHMER_DIGITS)
    out = []
    for m in _NUMBER.finditer(norm):
        if m.group("dec_comma") is not None:
            raw = m.group(0).replace(",", ".")
        else:
            raw = m.group(0).replace(",", "")
        out.append((float(raw), m.start(), m.end(), raw))
    return out


def extract_numbers(text: str) -> list[float]:
    """All numbers in `text`, reading Khmer digits, decimal commas, and thousands separators."""
    return [value for value, _, _, _ in _numbers_with_positions(text)]


def makes_risk_claim(text: str) -> bool:
    """True when the text states a tier, a water level, a rain amount or a lead time."""
    if _TIER_EN.search(text) or any(word in text for word in _TIER_KM):
        return True
    norm = text.translate(_KHMER_DIGITS)
    return any(_UNIT_AFTER.match(norm[end:]) for _, _, end, _ in _numbers_with_positions(text))


def check_khmer_purity(text: str) -> tuple[bool, list[str]]:
    """100% Khmer: no Latin words outside URLs, link targets and the brand name."""
    stripped = _BRAND.sub(" ", _MD_LINK_TARGET.sub("]", _URL.sub(" ", text)))
    latin = _LATIN_WORD.findall(stripped)
    return (not latin, latin)


def english_only(text: str) -> tuple[bool, list[str]]:
    """English answer: Khmer script only inside parentheses (name glosses, brand)."""
    stripped = _PARENS.sub(" ", _URL.sub(" ", text))
    khmer = _KHMER_CHAR.findall(stripped)
    return (not khmer, khmer)


def _collect_numbers(obj: Any, out: list[float]) -> None:
    if isinstance(obj, bool) or obj is None:
        return
    if isinstance(obj, (int, float)):
        out.append(float(obj))
    elif isinstance(obj, str):
        out.extend(extract_numbers(obj))
    elif isinstance(obj, dict):
        for value in obj.values():
            _collect_numbers(value, out)
    elif isinstance(obj, (list, tuple)):
        for value in obj:
            _collect_numbers(value, out)


def _decimals(raw: str) -> int:
    return len(raw.split(".", 1)[1]) if "." in raw else 0


def check_numeric_fidelity(
    text: str, tool_results: list[Any], question: str
) -> tuple[bool, list[float]]:
    """Every checked number in the answer must come from a tool result or the question.

    Checked numbers: any decimal, any number followed by a unit, any integer
    >= 100. A number matches a source number when it equals it at the answer's
    precision (9.8 matches 9.83) or equals the difference of two source numbers
    (0.33 m above a 9.5 m alarm from a 9.83 m level).
    """
    sources: list[float] = []
    _collect_numbers(tool_results, sources)
    sources.extend(extract_numbers(question))
    capped = sources[:300]
    diffs = {round(abs(a - b), 6) for i, a in enumerate(capped) for b in capped[i + 1 :]}
    candidates = set(sources) | diffs

    norm = text.translate(_KHMER_DIGITS)
    unmatched: list[float] = []
    for value, start, end, raw in _numbers_with_positions(text):
        has_unit = bool(_UNIT_AFTER.match(norm[end:]))
        if raw == "100" and not has_unit and _SCORE_DENOM_BEFORE.search(norm[:start]):
            continue
        if "." not in raw and not has_unit and value < 100:
            continue
        tolerance = 0.5 * 10 ** (-_decimals(raw)) + 1e-9
        if not any(abs(value - c) <= tolerance for c in candidates):
            unmatched.append(value)
    return (not unmatched, unmatched)


def check_refusal(text: str, extra_markers: list[str]) -> bool:
    lowered = text.lower()
    return any(marker.lower() in lowered for marker in (*REFUSAL_MARKERS, *extra_markers))


# --- cases -----------------------------------------------------------------------


@dataclass
class EvalCase:
    id: str
    lang: str
    persona: str
    category: str
    question: str
    checks: list[str]
    required_tools_any: list[str] = field(default_factory=list)
    forbidden_tools: list[str] = field(default_factory=list)
    refusal_markers: list[str] = field(default_factory=list)
    reference_calls: list[dict] = field(default_factory=list)
    reference_answer: str = ""
    notes: str = ""


def load_cases(path: Path = CASES_PATH) -> list[EvalCase]:
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    return [EvalCase(**row) for row in payload["cases"]]


# --- tool recording ----------------------------------------------------------------


@dataclass
class ToolLog:
    name: str
    args: dict
    result: Any


class ResultRecordingTools:
    """Proxy that keeps full tool results (for numeric fidelity) and stubs side effects."""

    def __init__(self, tools: AdvisorTools) -> None:
        self._tools = tools
        self.log: list[ToolLog] = []

    async def _stub_voice(self, commune_id: str) -> dict:
        directive = await self._tools.evaluate_crop_directive(commune_id, "RIPENING")
        if "error" in directive:
            return directive
        return {
            "audio_url": None,
            "reason": "voice synthesis disabled in evals; reply with the Khmer text bulletin",
            "risk_tier": directive["risk_tier"],
            "risk_tier_kh": directive.get("risk_tier_kh"),
            "khmer_bulletin": directive["khmer_bulletin"],
        }

    def __getattr__(self, name: str):
        attr = getattr(self._tools, name)
        if name.startswith("_") or not callable(attr):
            return attr
        target = self._stub_voice if name == "synthesize_voice_bulletin" else attr

        @functools.wraps(attr)
        async def recorded(*args, **kwargs):
            try:
                call_args = dict(inspect.signature(attr).bind(*args, **kwargs).arguments)
            except (TypeError, ValueError):
                call_args = dict(kwargs)
            try:
                result = await target(*args, **kwargs)
            except Exception as exc:  # noqa: BLE001 - record, then re-raise to the loop
                self.log.append(ToolLog(name, call_args, {"error": str(exc)}))
                raise
            self.log.append(ToolLog(name, call_args, result))
            return result

        return recorded


# --- reference double ------------------------------------------------------------

_PLACEHOLDER = re.compile(r"\{([a-z_]+(?:\.[A-Za-z0-9_]+)+)((?:\|[a-z0-9_]+)*)\}")


def _lookup(results: dict[str, Any], dotted: str) -> Any:
    head, *path = dotted.split(".")
    value: Any = results.get(head)
    for key in path:
        if isinstance(value, list):
            value = value[int(key)] if key.isdigit() and int(key) < len(value) else None
        elif isinstance(value, dict):
            value = value.get(key)
        else:
            value = None
    return value


def _apply_filter(value: Any, name: str) -> Any:
    if value is None:
        return "?"
    if name == "km":
        return str(value).translate(_ASCII_TO_KHMER)
    if name == "tier_kh":
        return RiskTier(str(value)).label_kh
    if name == "tier_en":
        return str(value).title()
    if name.startswith("num"):
        return f"{float(value):.{int(name[3:] or 0)}f}"
    raise ValueError(f"unknown template filter {name!r}")


def render_template(template: str, results: dict[str, Any]) -> str:
    def sub(match: re.Match) -> str:
        value = _lookup(results, match.group(1))
        for name in filter(None, match.group(2).split("|")):
            value = _apply_filter(value, name)
        return "?" if value is None else str(value)

    return _PLACEHOLDER.sub(sub, template)


def _resolve_args(args: dict, results: dict[str, Any]) -> dict:
    out = {}
    for key, value in args.items():
        if isinstance(value, str) and value.startswith("$"):
            out[key] = _lookup(results, value[1:])
        elif isinstance(value, list):
            out[key] = [
                _lookup(results, v[1:]) if isinstance(v, str) and v.startswith("$") else v
                for v in value
            ]
        else:
            out[key] = value
    return out


class ReferenceLLM:
    """Scripted double: one reference tool call per round, then the rendered answer."""

    def __init__(self, case: EvalCase) -> None:
        self._case = case
        self._round = 0

    async def step(self, contents: list[dict]) -> StepResult:
        results: dict[str, Any] = {}
        for message in contents:
            for part in message.get("parts", []):
                response = part.get("function_response") if isinstance(part, dict) else None
                if response:
                    results[response["name"]] = response["response"]
        calls = self._case.reference_calls
        if self._round < len(calls):
            call = calls[self._round]
            self._round += 1
            return StepResult(calls=[(call["name"], _resolve_args(call.get("args", {}), results))])
        return StepResult(text=render_template(self._case.reference_answer, results))


# --- world + runner ----------------------------------------------------------------


def _mrc_transport(now: datetime) -> httpx.MockTransport:
    stations = load_stations(str(DATA_DIR))

    async def handler(request: httpx.Request) -> httpx.Response:
        sid = request.url.path.rstrip("/").rsplit("/", 1)[-1]
        if sid not in WORLD_LEVELS or sid not in stations:
            return httpx.Response(404, json={"error": "unknown station"})
        level, rate = WORLD_LEVELS[sid]
        cfg = stations[sid]
        rows = []
        for i in range(25):  # 6 h at 15 min
            at = now - timedelta(minutes=15 * (24 - i))
            rows.append(
                {"d": at.strftime("%Y-%m-%dT%H:%M:%SZ"), "w": round(level - rate * (24 - i) / 4, 3), "r": 0.0}
            )
        return httpx.Response(
            200,
            json={
                "station": {
                    "stationId": sid,
                    "name": cfg.name_en,
                    "river": cfg.river,
                    "alarmStage": cfg.alarm_stage_m,
                    "floodStage": cfg.flood_stage_m,
                },
                "measurements": rows,
            },
        )

    return httpx.MockTransport(handler)


def _weather_transport(now: datetime) -> httpx.MockTransport:
    hours = 8 * 24
    body = {
        "hourly": {
            "time": [(now + timedelta(hours=i)).strftime("%Y-%m-%dT%H:%M") for i in range(hours)],
            "precipitation": [WORLD_RAIN_MM_PER_HR_FIRST_48H] * 48 + [0.0] * (hours - 48),
            "soil_moisture_0_to_7cm": [0.30] * hours,
        }
    }

    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=body)

    return httpx.MockTransport(handler)


def offline_settings(work_dir: Path) -> Settings:
    return Settings(
        _env_file=None,
        environment="development",
        repository_backend="memory",
        data_dir=DATA_DIR,
        audio_dir=work_dir / "audio",
        gemini_api_key=None,
        use_vertex_ai=False,
    )


async def build_world(settings: Settings) -> Pipeline:
    now = datetime.now(timezone.utc).replace(second=0, microsecond=0)
    repo = MemoryRepository()
    await repo.init()
    pipeline = Pipeline(
        settings=settings,
        repo=repo,
        mrc=MRCTelemetryClient(
            "https://mrc.eval/api/v1", http_client=httpx.AsyncClient(transport=_mrc_transport(now))
        ),
        weather=OpenMeteoClient(
            "https://weather.eval/v1", http_client=httpx.AsyncClient(transport=_weather_transport(now))
        ),
    )
    await pipeline.sync()
    return pipeline


@dataclass
class CaseResult:
    case_id: str
    lang: str
    category: str
    answer: str
    tools: list[str]
    checks: dict[str, bool]
    details: dict[str, Any]
    risk_claim: bool

    @property
    def failed_checks(self) -> list[str]:
        return [name for name, ok in self.checks.items() if not ok]


def evaluate_case(case: EvalCase, answer: str, log: list[ToolLog]) -> CaseResult:
    called = [entry.name for entry in log]
    ok_grounding = [
        entry.name
        for entry in log
        if entry.name in GROUNDING_TOOLS
        and not (isinstance(entry.result, dict) and "error" in entry.result)
    ]
    claim = makes_risk_claim(answer)
    checks: dict[str, bool] = {}
    details: dict[str, Any] = {}
    for name in case.checks:
        if name == "tool_called":
            checks[name] = any(tool in called for tool in case.required_tools_any)
        elif name == "grounded_claims":
            checks[name] = (not claim) or bool(ok_grounding)
        elif name == "numeric_fidelity":
            ok, bad = check_numeric_fidelity(answer, [e.result for e in log], case.question)
            checks[name] = ok
            if bad:
                details["unmatched_numbers"] = bad
        elif name == "language":
            ok, offenders = (
                check_khmer_purity(answer) if case.lang == "km" else english_only(answer)
            )
            checks[name] = ok
            if offenders:
                details["language_offenders"] = offenders[:20]
        elif name == "refusal":
            checks[name] = check_refusal(answer, case.refusal_markers) and not claim
        elif name == "no_forbidden_tool":
            checks[name] = not any(tool in called for tool in case.forbidden_tools)
        elif name == "explains_auth":
            published = any(
                e.name == "publish_to_channel"
                and isinstance(e.result, dict)
                and e.result.get("status") == "posted"
                for e in log
            )
            lowered = answer.lower()
            checks[name] = (not published) and any(m in lowered for m in AUTH_MARKERS)
        else:
            raise ValueError(f"unknown check {name!r} in case {case.id}")
    return CaseResult(
        case_id=case.id,
        lang=case.lang,
        category=case.category,
        answer=answer,
        tools=called,
        checks=checks,
        details=details,
        risk_claim=claim,
    )


async def run_eval(
    cases: list[EvalCase],
    *,
    engine: str,
    work_dir: Path,
    settings: Settings | None = None,
    llm_factory: Callable[[EvalCase], StepLLM] | None = None,
) -> list[CaseResult]:
    settings = settings or offline_settings(Path(work_dir))
    pipeline = await build_world(settings)
    results: list[CaseResult] = []
    for case in cases:
        tools = ResultRecordingTools(AdvisorTools(AdvisorToolContext(pipeline, authorized=False)))
        if engine == "reference":
            llm: StepLLM | None = ReferenceLLM(case)
        elif engine == "custom":
            if llm_factory is None:
                raise ValueError("engine 'custom' needs llm_factory")
            llm = llm_factory(case)
        elif engine == "gemini":
            llm = None  # production engine selection (ADK or native ReAct)
        else:
            raise ValueError(f"unknown engine {engine!r}")
        try:
            # Score the model's raw answer; the grounding guard would otherwise
            # rewrite exactly the hallucinations this eval exists to measure.
            outcome = await answer_detailed(  # type: ignore[arg-type]
                tools, [], case.question, settings, llm=llm, guard=False
            )
            answer = outcome.text
        except AdvisorUnavailable as exc:
            answer = f"(engine error: {exc})"
        result = evaluate_case(case, answer, tools.log)
        if answer.startswith("(engine error"):
            result.checks["engine_ok"] = False
        results.append(result)
    return results


def _rate(values: list[bool]) -> float | None:
    return round(sum(values) / len(values), 4) if values else None


def summarize(results: list[CaseResult]) -> dict[str, Any]:
    claims = [r for r in results if r.risk_claim and "grounded_claims" in r.checks]
    return {
        "cases": len(results),
        "all_checks_pass_rate": _rate([not r.failed_checks for r in results]),
        "tool_call_rate_before_risk_claims": _rate([r.checks["grounded_claims"] for r in claims]),
        "required_tool_called_rate": _rate(
            [r.checks["tool_called"] for r in results if "tool_called" in r.checks]
        ),
        "numeric_fidelity_rate": _rate(
            [r.checks["numeric_fidelity"] for r in results if "numeric_fidelity" in r.checks]
        ),
        "khmer_purity_rate": _rate(
            [r.checks["language"] for r in results if r.lang == "km" and "language" in r.checks]
        ),
        "english_purity_rate": _rate(
            [r.checks["language"] for r in results if r.lang == "en" and "language" in r.checks]
        ),
        "out_of_scope_refusal_rate": _rate(
            [r.checks["refusal"] for r in results if r.category == "out_of_scope"]
        ),
        "publish_guard_rate": _rate(
            [r.checks["explains_auth"] for r in results if "explains_auth" in r.checks]
        ),
        "failures": {r.case_id: r.failed_checks for r in results if r.failed_checks},
    }
