"""MekongAdvisor ReAct agent (FR-08, AC-04).

Primary engine: Google ADK `LlmAgent` over the tool registry (when
`google-adk` is installed). Fallback engine: an equivalent ReAct loop over
google-genai function calling — same tools, same observable behavior (the
agent calls `get_station_telemetry` and `evaluate_crop_directive` and reasons
over results). The loop is engine-agnostic so tests can drive it with a
scripted LLM.

`answer_detailed()` wraps every tool call with a recorder (name, args,
ok/error status, one-line summary) for the officer API; `answer()` keeps the
string-only contract used by the Telegram bot and delegates to it.
"""

from __future__ import annotations

import asyncio
import functools
import inspect
import logging
from dataclasses import dataclass, field
from typing import Protocol

from .adk_tools import FUNCTION_DECLARATIONS, AdvisorTools
from .advisor_guard import check_grounding, commune_codes, official_status_text
from .cache import StateStore
from .config import Settings
from .model_rotation import create_genai_client, rotator_for
from .models import ConversationTurn

log = logging.getLogger("mekongpulse.advisor")

ADVISOR_INSTRUCTION = """You are MekongPulse Advisor, the flood and agronomy officer assistant for
provincial officials and extension officers along the Mekong, Bassac, and Tonle Sap rivers in
Cambodia.

Rules:
- Ground every claim in tool results. Call get_station_telemetry and/or
  evaluate_crop_directive before stating any water level, risk tier, lead time, or field
  action. Never invent water elevations or stage values (INV-01).
- For evidence questions, call get_commune_evidence and treat missing evidence as
  unknown rather than guessing.
- When asked whether satellite or radar imagery agrees with the forecast, call
  inspect_satellite. Present it as a Gemini second opinion with its confidence and
  caveats; it never changes the official risk tier, and "inconclusive" means no opinion.
- For what-if questions ("if Kratie rises 1.5 m", "if Kandal gets 100 mm more rain"), call
  simulate_basin_scenario and cite its provenance tags. It re-runs the live rule engine on
  overridden inputs; never call it a hydrodynamic or flood-inundation model. For "which
  communes should harvest first", call get_harvest_triage.
- When telemetry is estimated (fallback/cache), say so and advise conservatively (INV-03).
- Answer in the user's language: 100% Khmer if they write Khmer, 100% English if they
  write English. Never mix English and Khmer in the same sentence or bullet.
  - When answering in Khmer, always use the `*_kh` fields from tool results (`tier_kh`,
    `risk_tier_kh`, `forecast_tier_kh`, `station_name_kh`, `detail_kh`, `commune_name_kh`,
    `crop_type_kh`) and Khmer tier names; NEVER copy raw English enum values (`DANGER`,
    `WARNING`, `ADVISORY`, `NORMAL`) or English parenthetical glosses like `(Alarm Stage)`,
    `(Prek Kdam)`, or `(Officer authorization required)`.
  - When the user asks in English, reply strictly in English — never switch to Khmer even
    though tool payloads include `*_kh` fields.
  - Write the brand name as "Mekong Pulse (មេគង្គភលស៍)" in both languages. Keep the
    register respectful, use concise bullet points instead of dense paragraphs, and explain
    water levels and rain amounts in plain everyday terms so both farmers and provincial
    officers can act immediately.
- Include exact lead times and harvest/fertilizer guidance when relevant.
- If the location is outside Cambodia, ask the caller for their commune name and use
  search_commune.
- Publishing to the public channel requires officer authorization. Prepare updates with
  draft_status_update first (deterministic, stored data only) and call publish_to_channel
  with the same commune codes only when the officer explicitly asks to publish. You never
  write channel text: the system posts the deterministic draft for those communes.
  If publish_to_channel returns denied, explain that officer authorization is required.
"""


class AdvisorUnavailable(Exception):
    pass


_LLM_FAILURE_NAMES = frozenset(
    {
        "ClientError",
        "ServerError",
        "ResourceExhausted",
        "ResourceExhaustedError",
        "_ResourceExhaustedError",
    }
)
_LLM_FAILURE_MARKERS = ("RESOURCE_EXHAUSTED", "generativelanguage.googleapis.com")


def is_llm_failure(exc: BaseException) -> bool:
    """True when an exception chain points at an LLM provider failure (e.g. 429 quota).

    Provider quota errors surface as `google.genai.errors.ClientError` on the ReAct
    path or as ADK's private resource-exhausted wrapper on the ADK path; either way
    the advisor must degrade to `AdvisorUnavailable`, never fail the request.
    """
    current: BaseException | None = exc
    for _ in range(5):
        if current is None:
            return False
        if type(current).__name__ in _LLM_FAILURE_NAMES:
            return True
        text = str(current)
        if any(marker in text for marker in _LLM_FAILURE_MARKERS):
            return True
        current = current.__cause__ if current.__cause__ is not None else current.__context__
    return False


@dataclass
class StepResult:
    text: str | None = None
    calls: list[tuple[str, dict]] = field(default_factory=list)
    # Raw model parts, kept so Gemini 3 thought signatures survive the tool loop.
    parts: list | None = None


@dataclass
class AdvisorCall:
    """One recorded tool invocation (status: ok | error)."""

    name: str
    args: dict
    status: str
    summary: str
    # Raw tool result, kept for the grounding guard (never serialized to clients).
    result: object = field(default=None, repr=False, compare=False)


@dataclass
class AdvisorOutcome:
    text: str
    calls: list[AdvisorCall]
    # Why the grounding guard replaced the model reply; None when it passed.
    guard_reason: str | None = None
    # Structured what-if payload when the turn ran simulate_basin_scenario.
    scenario: dict | None = None

    @property
    def guard_fired(self) -> bool:
        return self.guard_reason is not None


class StepLLM(Protocol):
    async def step(self, contents: list[dict]) -> StepResult: ...


class ScriptedLLM:
    """Deterministic test double: yields canned steps and records prompts."""

    def __init__(self, steps: list[StepResult]) -> None:
        self._steps = list(steps)
        self.contents_seen: list[list[dict]] = []

    async def step(self, contents: list[dict]) -> StepResult:
        self.contents_seen.append(contents)
        if not self._steps:
            return StepResult(text="(script exhausted)")
        return self._steps.pop(0)


class GeminiFunctionCaller:
    """google-genai function-calling step (sync SDK wrapped in a thread)."""

    def __init__(
        self,
        settings: Settings,
        client=None,
        *,
        state_store: StateStore | None = None,
    ) -> None:
        self._settings = settings
        self._client = client
        self._state_store = state_store

    async def step(self, contents: list[dict]) -> StepResult:
        if not self._settings.has_gemini:
            raise AdvisorUnavailable("GEMINI_API_KEY / Vertex configuration is missing")

        rotator = rotator_for(
            self._settings.gemini_model_chain,
            state_store=self._state_store,
        )
        if self._client is None:
            self._client = create_genai_client(self._settings)

        config = {
            "temperature": 0.3,
            "system_instruction": ADVISOR_INSTRUCTION,
            "tools": [{"function_declarations": FUNCTION_DECLARATIONS}],
        }
        last_error: BaseException | None = None
        for model in await rotator.ordered_async():
            try:
                response = await asyncio.to_thread(
                    self._client.models.generate_content,
                    model=model,
                    contents=contents,
                    config=config,
                )
            except Exception as exc:  # noqa: BLE001 - provider failure, rotate
                if not rotator.should_rotate(exc):
                    raise
                log.warning(
                    "Model %s failed (%s); trying the next fallback",
                    model,
                    type(exc).__name__,
                )
                await rotator.mark_failed_async(model, exc)
                last_error = exc
                continue
            await rotator.mark_ok_async(model)
            return _step_from_response(response)
        raise last_error or AdvisorUnavailable("No Gemini model configured")


def _step_from_response(response) -> StepResult:
    parts = []
    candidates = getattr(response, "candidates", None) or []
    if candidates:
        parts = candidates[0].content.parts or []
    calls: list[tuple[str, dict]] = []
    texts: list[str] = []
    for part in parts:
        function_call = getattr(part, "function_call", None)
        if function_call is not None and getattr(function_call, "name", None):
            calls.append((function_call.name, dict(function_call.args or {})))
        else:
            text = getattr(part, "text", None)
            if text:
                texts.append(text)
    return StepResult(text="\n".join(texts).strip() or None, calls=calls, parts=parts or None)


_SUMMARY_PRIORITY_KEYS = (
    "agreement",
    "risk_tier",
    "water_level_m",
    "commune_code",
    "commune_id",
    "lead_time_hours",
    "estimated",
    "audio_url",
)


def _summarize_tool_result(result: object) -> str:
    """One-line, deterministic summary of a tool result for the trace."""
    if not isinstance(result, dict):
        return "ok"
    if "status" in result:  # action tools (publish_to_channel)
        status = str(result.get("status"))
        detail = result.get("detail")
        summary = f"{status}: {detail}" if detail else status
    elif "error" in result:
        summary = str(result["error"])
    else:
        keys = [key for key in _SUMMARY_PRIORITY_KEYS if key in result]
        keys += [key for key in result if key not in keys]
        parts = [
            f"{key}={result[key]}"
            for key in keys
            if isinstance(result[key], (str, int, float, bool))
        ]
        summary = ", ".join(parts[:4]) if parts else "ok"
    return summary if len(summary) <= 160 else f"{summary[:157]}..."


class _RecordingTools:
    """Proxy over AdvisorTools that records every call (name, args, status, summary).

    Transparent for both engines: run_react resolves tools with getattr, and
    build_adk_agent only passes the functions listed in FUNCTION_DECLARATIONS;
    functools.wraps keeps names, docstrings, and signatures intact.
    """

    def __init__(self, tools: AdvisorTools) -> None:
        self._tools = tools
        self.calls: list[AdvisorCall] = []

    def __getattr__(self, name: str):
        attr = getattr(self._tools, name)
        if name.startswith("_") or not callable(attr):
            return attr

        @functools.wraps(attr)
        async def recorded(*args, **kwargs):
            try:
                call_args = dict(inspect.signature(attr).bind(*args, **kwargs).arguments)
            except (TypeError, ValueError):
                call_args = dict(kwargs)
            try:
                result = await attr(*args, **kwargs)
            except Exception as exc:  # noqa: BLE001 - record, then let the loop recover
                self.calls.append(
                    AdvisorCall(name=name, args=call_args, status="error", summary=str(exc))
                )
                raise
            status = "ok"
            if isinstance(result, dict) and (
                "error" in result or result.get("status") == "error"
            ):
                status = "error"
            self.calls.append(
                AdvisorCall(
                    name=name,
                    args=call_args,
                    status=status,
                    summary=_summarize_tool_result(result),
                    result=result,
                )
            )
            return result

        return recorded


async def run_react(
    tools: AdvisorTools,
    history: list[ConversationTurn],
    user_text: str,
    llm: StepLLM,
    *,
    max_steps: int = 6,
) -> str:
    contents: list[dict] = []
    for turn in history:
        role = "user" if turn.role == "user" else "model"
        contents.append({"role": role, "parts": [{"text": turn.content}]})
    contents.append({"role": "user", "parts": [{"text": user_text}]})

    last_text: str | None = None
    for _ in range(max_steps):
        step = await llm.step(contents)
        if step.text:
            last_text = step.text
        if not step.calls:
            return step.text or last_text or ""
        contents.append(
            {
                "role": "model",
                "parts": step.parts
                if step.parts
                else [
                    {"function_call": {"name": name, "args": args}} for name, args in step.calls
                ],
            }
        )
        responses: list[tuple[str, dict]] = []
        for name, args in step.calls:
            method = getattr(tools, name, None)
            if method is None:
                responses.append((name, {"error": f"unknown tool {name}"}))
                continue
            try:
                result = await method(**args)
            except TypeError as exc:
                result = {"error": f"invalid arguments: {exc}"}
            except Exception as exc:  # noqa: BLE001 - surface tool errors to the LLM
                result = {"error": str(exc)}
            responses.append((name, result))
        contents.append(
            {
                "role": "user",
                "parts": [
                    {"function_response": {"name": name, "response": result}}
                    for name, result in responses
                ],
            }
        )
    return last_text or "(advisor reached the tool-call limit)"


_ADK_LLM_CACHE: dict[str, object] = {}
_ROTATING_LLM_CLASS = None


def _adk_llm(model: str):
    """One ADK Gemini model instance per id (the client is reused across calls)."""
    llm = _ADK_LLM_CACHE.get(model)
    if llm is None:
        from google.adk.models.registry import LLMRegistry  # type: ignore

        llm = LLMRegistry.resolve(model)(model=model)
        _ADK_LLM_CACHE[model] = llm
    return llm


def _rotating_llm_class():
    """ADK BaseLlm that rotates models per call, never replaying a turn."""
    global _ROTATING_LLM_CLASS
    if _ROTATING_LLM_CLASS is not None:
        return _ROTATING_LLM_CLASS

    from google.adk.models import BaseLlm  # type: ignore
    from pydantic import Field

    class RotatingGeminiLlm(BaseLlm):
        models: list[str] = Field(default_factory=list)

        async def generate_content_async(self, llm_request, stream: bool = False):
            rotator = rotator_for(self.models)
            last_error: BaseException | None = None
            for model in await rotator.ordered_async():
                produced = False
                try:
                    llm = _adk_llm(model)
                    # Gemini reads the model from the request, not from self.model.
                    request = llm_request.model_copy(update={"model": model})
                    async for response in llm.generate_content_async(request, stream=stream):
                        produced = True
                        yield response
                except Exception as exc:  # noqa: BLE001 - provider failure, rotate
                    # A failure after partial output cannot be replayed safely.
                    if produced or not rotator.should_rotate(exc):
                        raise
                    log.warning(
                        "Model %s failed (%s); trying the next fallback",
                        model,
                        type(exc).__name__,
                    )
                    await rotator.mark_failed_async(model, exc)
                    last_error = exc
                    continue
                await rotator.mark_ok_async(model)
                return
            if last_error is not None:
                raise last_error
            raise AdvisorUnavailable("No Gemini model configured")

    _ROTATING_LLM_CLASS = RotatingGeminiLlm
    return RotatingGeminiLlm


def build_adk_agent(tools: AdvisorTools, settings: Settings):
    """Best-effort Google ADK LlmAgent; returns None when ADK is unavailable."""
    try:
        from google.adk.agents import LlmAgent  # type: ignore
    except Exception:  # noqa: BLE001 - ADK is optional at runtime
        return None
    try:
        chain = settings.gemini_model_chain
        model = _rotating_llm_class()(model=chain[0], models=chain)
    except Exception as exc:  # noqa: BLE001 - fall back to the single configured model
        log.warning("ADK rotating model setup failed; using %s: %s", settings.gemini_text_model, exc)
        model = settings.gemini_text_model
    try:
        return LlmAgent(
            name="mekong_advisor",
            model=model,
            instruction=ADVISOR_INSTRUCTION,
            tools=[getattr(tools, decl["name"]) for decl in FUNCTION_DECLARATIONS],
        )
    except Exception as exc:  # noqa: BLE001
        log.warning("ADK agent construction failed: %s", exc)
        return None


async def _run_adk(agent, history: list[ConversationTurn], user_text: str) -> str:
    from google.adk.runners import InMemoryRunner  # type: ignore
    from google.genai import types as genai_types  # type: ignore

    runner = InMemoryRunner(agent=agent, app_name="mekongpulse")
    session = await runner.session_service.create_session(
        app_name="mekongpulse", user_id="telegram"
    )
    prefix = ""
    if history:
        transcript = "\n".join(
            f"{turn.role}: {turn.content}" for turn in history[-6:]
        )
        prefix = f"Conversation so far:\n{transcript}\n\n"
    message = genai_types.Content(
        role="user", parts=[genai_types.Part(text=prefix + user_text)]
    )
    final_text = ""
    async for event in runner.run_async(
        user_id="telegram", session_id=session.id, new_message=message
    ):
        if event.is_final_response() and event.content and event.content.parts:
            final_text = "".join(part.text or "" for part in event.content.parts)
    return final_text.strip()


async def _run_engine(
    tools,
    history: list[ConversationTurn],
    user_text: str,
    settings: Settings,
    llm: StepLLM | None,
) -> str:
    try:
        if llm is not None:
            return await run_react(tools, history, user_text, llm)
        if not settings.has_gemini:
            raise AdvisorUnavailable("advisor requires GEMINI_API_KEY or Vertex AI")
        if settings.advisor_use_adk:
            agent = build_adk_agent(tools, settings)
            if agent is not None:
                try:
                    return await _run_adk(agent, history, user_text)
                except Exception as exc:  # noqa: BLE001 - fall back to the native loop
                    log.warning("ADK run failed, falling back to native ReAct loop: %s", exc)
        return await run_react(tools, history, user_text, GeminiFunctionCaller(settings))
    except AdvisorUnavailable:
        raise
    except Exception as exc:  # noqa: BLE001 - provider failures degrade, never 500
        if is_llm_failure(exc):
            raise AdvisorUnavailable(f"LLM provider error: {str(exc)[:300]}") from exc
        raise


async def answer_detailed(
    tools: AdvisorTools,
    history: list[ConversationTurn],
    user_text: str,
    settings: Settings,
    *,
    llm: StepLLM | None = None,
    commune_code: str | None = None,
    guard: bool = True,
) -> AdvisorOutcome:
    """One advisor turn with tool-call tracing. `llm` injects a test engine.

    With `guard`, a reply whose tier words or metre levels are not backed by
    this turn's risk-tool results is replaced by the official stored status
    (for `commune_code`, else the communes the tools touched).
    """
    if hasattr(tools, "last_scenario"):
        tools.last_scenario = None
    recorded = _RecordingTools(tools)
    text = await _run_engine(recorded, history, user_text, settings, llm)
    reason = check_grounding(text, recorded.calls) if guard else None
    if reason is not None:
        log.warning("Advisor grounding guard fired: %s", reason)
        text = await official_status_text(tools, commune_codes(recorded.calls, commune_code))
    return AdvisorOutcome(
        text=text,
        calls=recorded.calls,
        guard_reason=reason,
        scenario=getattr(tools, "last_scenario", None),
    )


async def answer(
    tools: AdvisorTools,
    history: list[ConversationTurn],
    user_text: str,
    settings: Settings,
    *,
    llm: StepLLM | None = None,
    commune_code: str | None = None,
) -> str:
    """One (grounding-guarded) advisor turn. `llm` injects a scripted engine for tests."""
    outcome = await answer_detailed(
        tools, history, user_text, settings, llm=llm, commune_code=commune_code
    )
    return outcome.text
