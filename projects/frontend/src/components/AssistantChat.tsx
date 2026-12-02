"use client";

import { useEffect, useRef, useState, type Dispatch, type SetStateAction } from "react";
import { useLocale, useTranslations } from "next-intl";
import ReactMarkdown, { type Components } from "react-markdown";
import remarkGfm from "remark-gfm";
import {
  api,
  ApiError,
  type AdvisorAction,
  type AdvisorScenarioPayload,
  type AdvisorToolCall,
} from "@/lib/api";
import { useRouter } from "@/i18n/navigation";
import { TIER_META } from "@/lib/design";
import {
  buildScenarioMapHref,
  consumePendingScenario,
  savePendingScenario,
  tierDeltas,
} from "@/lib/scenario-utils";
import { MicIcon, SendIcon, StopIcon } from "./icons";

export interface AssistantChatProps {
  /** Commune the conversation is grounded in; sent as commune_code. */
  communeCode?: string | null;
  /** Raw officer session token; absent means public/draft-only (read queries still work). */
  session?: string | null;
  /** Called when /advisor rejects the session (401) so the page can sign out. */
  onSessionInvalid?: () => void;
  /** Thread state is owned by the page so its header can clear it. */
  messages: ChatMessage[];
  setMessages: Dispatch<SetStateAction<ChatMessage[]>>;
}

export interface ChatMessage {
  role: "user" | "assistant";
  content: string;
  toolCalls?: AdvisorToolCall[];
  actions?: AdvisorAction[];
  guardFired?: boolean;
  scenario?: AdvisorScenarioPayload | null;
}

const MARKDOWN_COMPONENTS: Components = {
  a: ({ node: _node, ...props }) => <a {...props} target="_blank" rel="noopener noreferrer" />,
  table: ({ node: _node, ...props }) => (
    <div className="assistant-md-table">
      <table {...props} />
    </div>
  ),
};

const HISTORY_TURNS = 6;
const MAX_RECORDING_SECONDS = 60;
const PREFERRED_MIME = "audio/webm;codecs=opus";

const TOOL_NAME_KEYS = new Set([
  "get_station_telemetry",
  "resolve_commune_by_location",
  "search_commune",
  "evaluate_crop_directive",
  "synthesize_voice_bulletin",
  "get_commune_evidence",
  "draft_status_update",
  "publish_to_channel",
  "simulate_basin_scenario",
  "get_harvest_triage",
]);

const ACTION_STATUS_KEYS = new Set(["posted", "denied", "unavailable", "error"]);

function readAsDataUrl(blob: Blob): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result));
    reader.onerror = () => reject(reader.error);
    reader.readAsDataURL(blob);
  });
}

export function AssistantChat({
  communeCode,
  session,
  onSessionInvalid,
  messages,
  setMessages,
}: AssistantChatProps) {
  const t = useTranslations("Officer");
  const tierT = useTranslations("Tier");
  const router = useRouter();
  const locale = useLocale() === "en" ? "en" : "km";
  const [input, setInput] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const [voiceSupported, setVoiceSupported] = useState(false);
  const [recording, setRecording] = useState(false);
  const [elapsed, setElapsed] = useState(0);
  const [level, setLevel] = useState(0);
  const [transcribing, setTranscribing] = useState(false);
  const [voiceError, setVoiceError] = useState<string | null>(null);

  const threadRef = useRef<HTMLDivElement | null>(null);
  const inputRef = useRef<HTMLInputElement | null>(null);
  const formRef = useRef<HTMLFormElement | null>(null);
  const recorderRef = useRef<MediaRecorder | null>(null);
  const streamRef = useRef<MediaStream | null>(null);
  const chunksRef = useRef<Blob[]>([]);
  const discardRef = useRef(false);
  const startedAtRef = useRef(0);
  const timerRef = useRef<number | null>(null);
  const audioContextRef = useRef<AudioContext | null>(null);
  const levelTimerRef = useRef<number | null>(null);
  const peakLevelRef = useRef(0);
  const levelSupportedRef = useRef(false);

  useEffect(() => {
    setVoiceSupported(
      typeof MediaRecorder !== "undefined" && typeof navigator.mediaDevices?.getUserMedia === "function",
    );
  }, []);

  useEffect(() => {
    const thread = threadRef.current;
    if (thread) thread.scrollTop = thread.scrollHeight;
  }, [messages, busy]);

  useEffect(() => {
    return () => {
      discardRef.current = true;
      stopTimer();
      const recorder = recorderRef.current;
      if (recorder && recorder.state !== "inactive") recorder.stop();
      recorderRef.current = null;
      releaseStream();
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  function stopTimer() {
    if (timerRef.current !== null) {
      window.clearInterval(timerRef.current);
      timerRef.current = null;
    }
  }

  function stopLevelMonitor() {
    if (levelTimerRef.current !== null) {
      window.clearInterval(levelTimerRef.current);
      levelTimerRef.current = null;
    }
    const context = audioContextRef.current;
    audioContextRef.current = null;
    if (context) void context.close().catch(() => undefined);
    setLevel(0);
  }

  function startLevelMonitor(stream: MediaStream) {
    stopLevelMonitor();
    const AudioCtor =
      window.AudioContext ||
      (window as unknown as { webkitAudioContext?: typeof AudioContext }).webkitAudioContext;
    if (!AudioCtor) {
      levelSupportedRef.current = false;
      return;
    }
    try {
      const context = new AudioCtor();
      const source = context.createMediaStreamSource(stream);
      const analyser = context.createAnalyser();
      analyser.fftSize = 512;
      source.connect(analyser);
      audioContextRef.current = context;
      levelSupportedRef.current = true;
      peakLevelRef.current = 0;
      const data = new Uint8Array(analyser.fftSize);
      void context.resume().catch(() => undefined);
      levelTimerRef.current = window.setInterval(() => {
        analyser.getByteTimeDomainData(data);
        let sum = 0;
        for (const value of data) {
          const centred = (value - 128) / 128;
          sum += centred * centred;
        }
        const rms = Math.sqrt(sum / data.length);
        if (rms > peakLevelRef.current) peakLevelRef.current = rms;
        setLevel((current) => current * 0.65 + Math.min(1, rms * 8) * 0.35);
      }, 100);
    } catch {
      levelSupportedRef.current = false;
    }
  }

  function releaseStream() {
    stopLevelMonitor();
    streamRef.current?.getTracks().forEach((track) => track.stop());
    streamRef.current = null;
  }

  function stopRecording() {
    const recorder = recorderRef.current;
    if (recorder && recorder.state !== "inactive") recorder.stop();
    stopTimer();
    setRecording(false);
  }

  function cancelRecording() {
    discardRef.current = true;
    stopRecording();
  }

  async function startRecording() {
    if (recording || transcribing) return;
    setVoiceError(null);
    let stream: MediaStream;
    try {
      stream = await navigator.mediaDevices.getUserMedia({
        audio: {
          echoCancellation: true,
          noiseSuppression: true,
          autoGainControl: true,
        },
      });
    } catch {
      setVoiceError(t("voice.errors.denied"));
      return;
    }
    streamRef.current = stream;
    startLevelMonitor(stream);

    let recorder: MediaRecorder;
    try {
      recorder =
        typeof MediaRecorder.isTypeSupported === "function" && MediaRecorder.isTypeSupported(PREFERRED_MIME)
          ? new MediaRecorder(stream, { mimeType: PREFERRED_MIME })
          : new MediaRecorder(stream);
    } catch {
      releaseStream();
      setVoiceError(t("voice.errors.unsupported"));
      return;
    }

    chunksRef.current = [];
    discardRef.current = false;
    recorder.ondataavailable = (event) => {
      if (event.data.size > 0) chunksRef.current.push(event.data);
    };
    recorder.onstop = () => {
      void transcribeRecording(recorder);
    };
    recorder.onerror = () => {
      discardRef.current = true;
      setVoiceError(t("voice.errors.failed"));
    };
    recorderRef.current = recorder;
    recorder.start();
    startedAtRef.current = Date.now();
    setElapsed(0);
    setRecording(true);
    timerRef.current = window.setInterval(() => {
      const seconds = Math.floor((Date.now() - startedAtRef.current) / 1000);
      setElapsed(Math.min(seconds, MAX_RECORDING_SECONDS));
      if (seconds >= MAX_RECORDING_SECONDS) stopRecording();
    }, 500);
  }

  async function transcribeRecording(recorder: MediaRecorder) {
    const durationMs = Date.now() - startedAtRef.current;
    const peak = peakLevelRef.current;
    const hadLevel = levelSupportedRef.current;
    const fullMime = recorder.mimeType || "audio/webm";
    const mimeType = fullMime.split(";")[0] || "audio/webm";
    recorderRef.current = null;
    const chunks = chunksRef.current;
    chunksRef.current = [];
    const blob = new Blob(chunks, { type: fullMime });
    releaseStream();
    if (discardRef.current || chunks.length === 0) return;
    if (durationMs < 1200) {
      setVoiceError(t("voice.errors.tooShort"));
      return;
    }
    if ((hadLevel && peak < 0.01) || blob.size < 2500) {
      setVoiceError(t("voice.errors.silent"));
      return;
    }

    setTranscribing(true);
    try {
      const dataUrl = await readAsDataUrl(blob);
      const { text } = await api.transcribe({
        audio_base64: dataUrl.slice(dataUrl.indexOf(",") + 1),
        mime_type: mimeType,
        locale_hint: locale,
      });
      const transcript = text.trim();
      if (!transcript) {
        setVoiceError(t("voice.errors.noSpeech"));
        return;
      }
      setInput((current) => (current ? `${current} ${transcript}` : transcript));
      window.requestAnimationFrame(() => inputRef.current?.focus());
    } catch (err) {
      setVoiceError(
        err instanceof ApiError
          ? err.status === 413
            ? t("voice.errors.tooLarge")
            : err.status === 422
              ? t("voice.errors.tooShort")
              : err.status === 503
                ? t("voice.errors.unavailable")
                : t("voice.errors.failed")
          : t("voice.errors.network"),
      );
    } finally {
      setTranscribing(false);
    }
  }

  async function send(text: string) {
    const message = text.trim();
    if (!message || busy) return;
    const history = messages.slice(-HISTORY_TURNS).map(({ role, content }) => ({ role, content }));
    setMessages((current) => [...current, { role: "user", content: message }]);
    setInput("");
    setBusy(true);
    setError(null);
    try {
      const reply = await api.advisor(
        {
          message,
          history,
          locale,
          ...(communeCode ? { commune_code: communeCode } : {}),
        },
        session ?? undefined,
      );
      setMessages((current) => [
        ...current,
        {
          role: "assistant",
          content: reply.reply,
          toolCalls: reply.tool_calls,
          actions: reply.actions,
          guardFired: reply.grounding_guard?.fired ?? false,
          scenario: reply.scenario ?? null,
        },
      ]);
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        onSessionInvalid?.();
        setError(t("errors.sessionExpired"));
      } else {
        setError(
          err instanceof ApiError
            ? err.status === 503
              ? t("errors.unavailable")
              : t("errors.server")
            : t("errors.network"),
        );
      }
    } finally {
      setBusy(false);
    }
  }

  function toolLabel(name: string): string {
    return TOOL_NAME_KEYS.has(name) ? t(`tools.${name}`) : name;
  }

  function actionLabel(action: AdvisorAction): string {
    if (action.type === "telegram_post" && ACTION_STATUS_KEYS.has(action.status)) {
      return t(`actions.telegram_post.${action.status}`);
    }
    return t("actions.unknown", { status: action.status });
  }

  function openScenarioMap(scenario: AdvisorScenarioPayload) {
    // Restored threads drop the per-commune rows; the map then re-runs from the URL.
    if (scenario.result.scenario_risks.length > 0) {
      savePendingScenario(scenario);
    } else {
      consumePendingScenario();
    }
    router.push(buildScenarioMapHref(scenario.request));
  }

  const clock = `${Math.floor(elapsed / 60)}:${String(elapsed % 60).padStart(2, "0")}`;
  const starterKeys = session
    ? (["summary", "draft", "post"] as const)
    : (["publicRisk", "publicFarmers", "publicRiver"] as const);

  return (
    <div className="assistant-chat">
      <div className="assistant-thread" ref={threadRef} aria-label={t("conversationAria")}>
        {messages.length === 0 ? (
          <div className="assistant-welcome">
            <h1 className="headline-medium assistant-welcome-title">{t("welcomeTitle")}</h1>
            <p className="body-medium assistant-welcome-sub">{t("welcomeBody")}</p>
            <div className="assistant-prompts">
              {starterKeys.map((key) => (
                <button
                  key={key}
                  type="button"
                  className="chip label-medium"
                  disabled={busy || recording}
                  onClick={() => void send(t(`quickPrompts.${key}`))}
                >
                  {t(`quickPrompts.${key}`)}
                </button>
              ))}
            </div>
          </div>
        ) : (
          <h1 className="sr-only">{t("welcomeTitle")}</h1>
        )}
        {messages.map((message, index) => (
          <div key={index} className="officer-turn" data-role={message.role}>
            <span className="officer-role label-small">
              {message.role === "user" ? t("you") : t("assistant")}
            </span>
            <div className="officer-bubble body-medium" data-role={message.role}>
              {message.role === "assistant" ? (
                <div className="assistant-md">
                  <ReactMarkdown remarkPlugins={[remarkGfm]} components={MARKDOWN_COMPONENTS}>
                    {message.content}
                  </ReactMarkdown>
                </div>
              ) : (
                message.content
              )}
            </div>
            {message.scenario && (
              <section className="chat-scenario-card" aria-label={t("scenarioCard.title")}>
                <div className="chat-scenario-head">
                  <span className="label-small chat-scenario-title">{t("scenarioCard.title")}</span>
                  <span className="body-small mono">
                    {t("scenarioCard.summary", {
                      count: message.scenario.result.escalated_count,
                      ms: message.scenario.result.execution_ms.toFixed(0),
                    })}
                  </span>
                </div>
                <ul className="scenario-deltas" aria-label={t("scenarioCard.deltasAria")}>
                  {tierDeltas(message.scenario.result).map(({ tier, baseline, scenario }) => (
                    <li
                      key={tier}
                      className="scenario-delta label-small"
                      data-changed={baseline !== scenario}
                    >
                      <span
                        className="swatch"
                        style={{ background: TIER_META[tier].color }}
                        aria-hidden="true"
                      />
                      <span>{tierT(tier)}</span>
                      <span className="mono">
                        {baseline} → {scenario}
                      </span>
                    </li>
                  ))}
                </ul>
                {message.scenario.result.provenance_tags.length > 0 && (
                  <div className="provenance-chips" aria-label={t("scenarioCard.provenanceAria")}>
                    {message.scenario.result.provenance_tags.map((tag) => (
                      <span key={tag} className="provenance-chip label-small mono">
                        {tag}
                      </span>
                    ))}
                  </div>
                )}
                <button
                  type="button"
                  className="btn btn--filled btn--compact label-small chat-scenario-cta"
                  onClick={() => openScenarioMap(message.scenario!)}
                >
                  {t("scenarioCard.viewOnMap")}
                </button>
              </section>
            )}
            {message.toolCalls && message.toolCalls.length > 0 && (
              <details className="officer-tools">
                <summary className="label-small">{t("toolsUsed", { count: message.toolCalls.length })}</summary>
                <ul>
                  {message.toolCalls.map((call, callIndex) => (
                    <li key={callIndex}>
                      <span className="tool-name label-small">{toolLabel(call.name)}</span>
                      <span className="tool-status label-small" data-status={call.status}>
                        {call.status === "error" ? t("toolStatuses.error") : t("toolStatuses.ok")}
                      </span>
                      {call.summary && <p className="body-small muted">{call.summary}</p>}
                    </li>
                  ))}
                </ul>
              </details>
            )}
            {message.guardFired && (
              <p className="officer-action label-small" data-status="guard">
                {t("guardFired")}
              </p>
            )}
            {message.actions?.map((action, actionIndex) => (
              <p key={actionIndex} className="officer-action label-small" data-status={action.status}>
                {actionLabel(action)}
                {action.detail ? ` — ${action.detail}` : ""}
              </p>
            ))}
          </div>
        ))}
        {busy && (
          <p className="body-medium muted" aria-live="polite">
            {t("thinking")}
          </p>
        )}
      </div>

      <div className="assistant-compose">
        {recording && (
          <div className="voice-strip" role="status">
            <span className="voice-dot" aria-hidden="true" />
            <span className="label-medium">{t("voice.recording")}</span>
            <span className="voice-time body-medium">{clock}</span>
            <span className="voice-level" aria-hidden="true">
              <span
                style={{ width: `${Math.round(Math.max(0.02, Math.min(1, level)) * 100)}%` }}
              />
            </span>
            <span className="body-small muted">{t("voice.limit")}</span>
            <span className="spacer" />
            <button
              type="button"
              className="btn btn--filled btn--compact label-small"
              onClick={stopRecording}
            >
              <StopIcon /> {t("voice.stop")}
            </button>
            <button type="button" className="btn btn--outline btn--compact label-small" onClick={cancelRecording}>
              {t("voice.cancel")}
            </button>
          </div>
        )}

        {transcribing && (
          <p className="body-small muted" style={{ margin: 0 }} role="status">
            {t("voice.transcribing")}
          </p>
        )}

        <form
          ref={formRef}
          className="officer-composer"
          onSubmit={(event) => {
            event.preventDefault();
            void send(input);
          }}
        >
          {voiceSupported && (
            <button
              type="button"
              className="btn mic-btn"
              data-recording={recording}
              disabled={busy || transcribing || recording}
              aria-label={t("voice.start")}
              title={t("voice.start")}
              onClick={() => void startRecording()}
            >
              <MicIcon />
            </button>
          )}
          <label htmlFor="assistant-message" className="sr-only">
            {t("inputAria")}
          </label>
          <input
            ref={inputRef}
            className="text-field officer-input"
            type="text"
            id="assistant-message"
            name="message"
            value={input}
            placeholder={t("inputPlaceholder")}
            maxLength={2000}
            disabled={recording}
            onChange={(event) => setInput(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === "Enter") {
                event.preventDefault();
                // Guard Khmer/CJK IME composition (including Safari keyCode 229).
                if (event.nativeEvent.isComposing || event.keyCode === 229) return;
                formRef.current?.requestSubmit();
              }
            }}
          />
          <button
            type="submit"
            className="btn btn--filled officer-send"
            disabled={busy || recording || input.trim().length === 0}
            aria-label={t("sendAria")}
          >
            <SendIcon />
          </button>
        </form>

        {voiceError && (
          <p className="error-banner body-small" role="alert">
            {voiceError}
          </p>
        )}
        {error && (
          <p className="error-banner body-small" role="alert">
            {error}
          </p>
        )}
      </div>
    </div>
  );
}
