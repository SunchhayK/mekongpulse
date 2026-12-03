"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { useLocale, useTranslations } from "next-intl";
import QRCode from "qrcode";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import {
  api,
  ApiError,
  type AgentRun,
  type AgentRunStatus,
  type AuditChainResponse,
  type ApproveTarget,
  type ChannelInfo,
  type OfficerSession,
} from "@/lib/api";
import { intlLocale } from "@/lib/design";
import { formatAudioDeliverySeconds } from "@/lib/scenario-utils";
import { exerciseApproveEnabled } from "@/lib/watch-utils";

// Fast silent poll of runs only (the audit chain refreshes on mount, approve and
// manual re-verify) so escalations land near-instantly; paused while hidden.
const POLL_MS = 5_000;
const HASH_PREVIEW = 12;

function shortHash(hash: string): string {
  return hash.length > HASH_PREVIEW ? `${hash.slice(0, HASH_PREVIEW)}…` : hash;
}

function downloadCapXml(run: AgentRun) {
  if (!run.cap_xml) return;
  const blob = new Blob([run.cap_xml], { type: "application/xml" });
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = `${run.cap_identifier || run.id}.xml`;
  document.body.appendChild(link);
  link.click();
  link.remove();
  URL.revokeObjectURL(url);
}

interface WatchRunsProps {
  session: OfficerSession | null;
  communeCode: string | null;
  onSessionInvalid: () => void;
  onPendingChange?: (count: number) => void;
}

const STATUS_CLASS: Record<AgentRunStatus, string> = {
  pending_approval: "watch-status--pending",
  publishing: "watch-status--pending",
  published: "watch-status--published",
  rejected: "watch-status--rejected",
  failed: "watch-status--failed",
};

export function WatchRuns({
  session,
  communeCode,
  onSessionInvalid,
  onPendingChange,
}: WatchRunsProps) {
  const t = useTranslations("Watch");
  const locale = useLocale();
  const [runs, setRuns] = useState<AgentRun[]>([]);
  const [loading, setLoading] = useState(false);
  const [creating, setCreating] = useState(false);
  const [busy, setBusy] = useState<string | null>(null);
  const [editing, setEditing] = useState<{ id: string; khmer: string; english: string } | null>(
    null,
  );
  const [error, setError] = useState<string | null>(null);
  const [audit, setAudit] = useState<AuditChainResponse | null>(null);
  const [channel, setChannel] = useState<ChannelInfo | null>(null);
  const [qrOpen, setQrOpen] = useState(false);
  const [qrDataUrl, setQrDataUrl] = useState<string | null>(null);
  const [copiedHash, setCopiedHash] = useState<string | null>(null);
  // Bumped around every local mutation of `runs`; a poll that started under an older
  // generation is discarded so it cannot overwrite a fresher approve/reject/run result.
  const mutationGenRef = useRef(0);

  const joinUrl = channel?.join_url ?? null;
  const exerciseEnabled = exerciseApproveEnabled(channel);
  const [busyTarget, setBusyTarget] = useState<ApproveTarget>("public");

  useEffect(() => {
    let cancelled = false;
    api
      .watchChannelInfo()
      .then((info) => {
        if (!cancelled) setChannel(info);
      })
      .catch(() => {
        if (!cancelled) {
          setChannel({
            configured: false,
            channel_label: null,
            join_url: null,
            exercise_channel_configured: false,
          });
        }
      });
    return () => {
      cancelled = true;
    };
  }, []);

  useEffect(() => {
    if (!qrOpen || !joinUrl) {
      setQrDataUrl(null);
      return;
    }
    let cancelled = false;
    QRCode.toDataURL(joinUrl, { margin: 2, width: 180 })
      .then((dataUrl) => {
        if (!cancelled) setQrDataUrl(dataUrl);
      })
      .catch(() => {
        if (!cancelled) setQrDataUrl(null);
      });
    return () => {
      cancelled = true;
    };
  }, [qrOpen, joinUrl]);

  const refreshAudit = useCallback(async (token: string) => {
    try {
      setAudit(await api.watchAuditChain(token));
    } catch {
      // The badge is informational; a failed fetch keeps the last known state.
    }
  }, []);

  async function copyHash(hash: string) {
    try {
      await navigator.clipboard.writeText(hash);
      setCopiedHash(hash);
      window.setTimeout(() => setCopiedHash((current) => (current === hash ? null : current)), 2000);
    } catch {
      setCopiedHash(null);
    }
  }

  const pendingCount = runs.filter((run) => run.status === "pending_approval").length;
  const orderedRuns = [...runs].sort(
    (a, b) =>
      Number(b.status === "pending_approval") - Number(a.status === "pending_approval"),
  );

  useEffect(() => {
    onPendingChange?.(pendingCount);
  }, [pendingCount, onPendingChange]);

  const formatTime = useCallback(
    (iso: string | null) => {
      if (!iso) return "—";
      const date = new Date(iso);
      if (Number.isNaN(date.getTime())) return "—";
      return new Intl.DateTimeFormat(intlLocale(locale), {
        timeZone: "Asia/Phnom_Penh",
        dateStyle: "medium",
        timeStyle: "short",
      }).format(date);
    },
    [locale],
  );

  const fail = useCallback(
    (err: unknown) => {
      if (err instanceof ApiError && err.status === 401) {
        onSessionInvalid();
        return;
      }
      const detail = err instanceof ApiError ? err.message : null;
      setError(detail ? `${t("actionFailed")} ${detail}` : t("actionFailed"));
    },
    [onSessionInvalid, t],
  );

  useEffect(() => {
    if (!session) {
      setRuns([]);
      setAudit(null);
      return;
    }
    let cancelled = false;
    const handleError = (err: unknown) => {
      if (cancelled) return;
      if (err instanceof ApiError && err.status === 401) {
        onSessionInvalid();
      } else {
        setError(t("loadFailed"));
      }
    };
    const initialLoad = async () => {
      setLoading(true);
      try {
        const [payload, chain] = await Promise.all([
          api.watchRuns(session.session),
          api.watchAuditChain(session.session).catch(() => null),
        ]);
        if (cancelled) return;
        setRuns(payload.runs);
        if (chain) setAudit(chain);
      } catch (err) {
        handleError(err);
      } finally {
        if (!cancelled) setLoading(false);
      }
    };
    const poll = async () => {
      const gen = mutationGenRef.current;
      try {
        const payload = await api.watchRuns(session.session);
        if (cancelled || mutationGenRef.current !== gen) return;
        setRuns(payload.runs);
        // A successful poll clears a stale load error, but keeps action errors visible.
        const loadFailed = t("loadFailed");
        setError((current) => (current === loadFailed ? null : current));
      } catch (err) {
        handleError(err);
      }
    };
    void initialLoad();
    const timer = window.setInterval(() => {
      if (document.visibilityState === "visible") void poll();
    }, POLL_MS);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
    // `t` is stable for the locale; excluding it avoids re-creating the poller.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [session, onSessionInvalid]);

  async function runWatch() {
    if (!session || creating) return;
    setCreating(true);
    setError(null);
    mutationGenRef.current += 1;
    try {
      const { run } = await api.watchRun(session.session, communeCode);
      mutationGenRef.current += 1;
      setRuns((current) => [run, ...current].slice(0, 10));
    } catch (err) {
      fail(err);
    } finally {
      setCreating(false);
    }
  }

  async function approve(run: AgentRun, target: ApproveTarget = "public") {
    if (!session || busy) return;
    const edits = editing?.id === run.id ? editing : null;
    setBusy(run.id);
    setBusyTarget(target);
    setError(null);
    mutationGenRef.current += 1;
    try {
      const { run: updated } = await api.approveRun(
        session.session,
        run.id,
        edits?.khmer,
        edits?.english,
        target === "exercise" ? { target } : undefined,
      );
      mutationGenRef.current += 1;
      setRuns((current) => current.map((item) => (item.id === updated.id ? updated : item)));
      setEditing(null);
      void refreshAudit(session.session);
    } catch (err) {
      fail(err);
    } finally {
      setBusy(null);
    }
  }

  async function reject(run: AgentRun) {
    if (!session || busy) return;
    setBusy(run.id);
    setError(null);
    try {
      mutationGenRef.current += 1;
      const { run: updated } = await api.rejectRun(session.session, run.id);
      mutationGenRef.current += 1;
      setRuns((current) => current.map((item) => (item.id === updated.id ? updated : item)));
      if (editing?.id === run.id) setEditing(null);
    } catch (err) {
      fail(err);
    } finally {
      setBusy(null);
    }
  }

  return (
    <section className="card watch-card" aria-label={t("title")}>
      <div className="watch-action">
        <div className="watch-action-copy">
          <p className="watch-action-label label-small">{t("startTitle")}</p>
          <h2 className="title-small" style={{ margin: "2px 0 4px" }}>
            {communeCode ? t("runOn", { code: communeCode }) : t("runHighest")}
          </h2>
          <p className="body-small muted" style={{ margin: 0 }}>
            {t("intro")}
          </p>
        </div>
        <div className="watch-action-buttons">
          <button
            type="button"
            className="btn btn--filled label-medium watch-run-btn"
            onClick={() => void runWatch()}
            disabled={!session || creating}
          >
            {creating ? t("running") : t("runWatch")}
          </button>
          <button
            type="button"
            className="btn btn--outline label-medium"
            aria-expanded={qrOpen}
            aria-controls="watch-qr-card"
            onClick={() => setQrOpen((open) => !open)}
          >
            {t("qrButton")}
          </button>
        </div>
      </div>

      {qrOpen && (
        <div className="watch-qr-card" id="watch-qr-card">
          {joinUrl ? (
            <>
              {qrDataUrl ? (
                // eslint-disable-next-line @next/next/no-img-element
                <img
                  className="watch-qr-img"
                  src={qrDataUrl}
                  width={180}
                  height={180}
                  alt={t("qrAlt", { channel: channel?.channel_label || joinUrl })}
                />
              ) : (
                <div className="shimmer watch-qr-img" aria-busy="true" />
              )}
              <div className="watch-qr-copy">
                {channel?.channel_label && (
                  <p className="title-small" style={{ margin: 0 }}>
                    {channel.channel_label}
                  </p>
                )}
                <p className="body-small" style={{ margin: 0 }}>
                  {t("qrInstruction")}
                </p>
                <a className="body-small watch-qr-link mono" href={joinUrl} target="_blank" rel="noreferrer">
                  {joinUrl}
                </a>
              </div>
            </>
          ) : (
            <p className="body-small muted" style={{ margin: 0 }}>
              {channel ? t("qrUnconfigured") : t("qrLoading")}
            </p>
          )}
        </div>
      )}

      {error && (
        <p className="error-banner body-small" role="alert">
          {error}
        </p>
      )}
      {!session && <p className="body-small muted">{t("signIn")}</p>}
      {session && orderedRuns.length === 0 && !loading && (
        <p className="body-small muted watch-empty">{t("empty")}</p>
      )}

      <div className="watch-inbox-head">
        <h3 className="title-small" style={{ margin: 0 }}>
          {t("recent")}
        </h3>
        {pendingCount > 0 && (
          <span className="watch-count label-small">
            {t("pendingCount", { count: pendingCount })}
          </span>
        )}
        {audit && session && (
          <button
            type="button"
            className={`audit-badge label-small ${audit.valid ? "audit-badge--ok" : "audit-badge--bad"}`}
            title={`${audit.valid ? t("auditValidTitle") : audit.errors.join("\n")}\n${t("auditReverify")}`}
            aria-label={t("auditReverify")}
            onClick={() => void refreshAudit(session.session)}
          >
            {audit.valid
              ? t("auditValid", { count: audit.count })
              : t("auditInvalid", { count: audit.errors.length })}
          </button>
        )}
        <a
          className="cap-feed-link label-small mono"
          href={api.capFeedUrl()}
          target="_blank"
          rel="noopener noreferrer"
          title={t("capFeedTitle")}
        >
          {t("capFeed")}
        </a>
      </div>

      <div className="watch-list" aria-live="polite">
        {orderedRuns.map((run) => {
          const name =
            locale === "km"
              ? run.commune_name_kh || run.commune_name_en || run.commune_code
              : run.commune_name_en || run.commune_name_kh || run.commune_code;
          const isEditing = editing?.id === run.id;
          const pending = run.status === "pending_approval";
          const voiceSeconds = formatAudioDeliverySeconds(run.published_at, run.audio_sent_at);
          return (
            <article key={run.id} className={`watch-run watch-run--${run.status}`}>
              <div className="watch-run-head">
                <div>
                  <span className="watch-run-title">{name}</span>{" "}
                  <span className="body-small muted">{run.commune_code}</span>
                </div>
                <span className="watch-run-pills">
                  {run.exercise && (
                    <span
                      className="status-pill status-pill--muted label-small"
                      title={t("exerciseBadgeTitle")}
                    >
                      {t("exerciseBadge")}
                    </span>
                  )}
                  <span className={`status-pill watch-status ${STATUS_CLASS[run.status]}`}>
                    {t(run.status)}
                  </span>
                </span>
              </div>
              <p className="body-small muted watch-meta">
                {run.trigger === "transition"
                  ? t("triggerTransition")
                  : run.trigger === "satellite_mismatch"
                    ? t("triggerSatelliteMismatch")
                    : t("triggerManual")}
                {" · "}
                {t("created", { time: formatTime(run.created_at) })}
                {" · "}
                {t("tierChange", {
                  previous: run.previous_tier || t("noPrevious"),
                  current: run.current_tier,
                })}
              </p>

              {run.rationale && (
                <div className="watch-section">
                  <span className="label-small muted">{t("rationale")}</span>
                  <div className="watch-rationale assistant-md">
                    <ReactMarkdown remarkPlugins={[remarkGfm]}>
                      {run.rationale}
                    </ReactMarkdown>
                  </div>
                </div>
              )}

              {run.tool_calls.length > 0 ? (
                <details className="watch-tools">
                  <summary className="body-small muted">
                    {t("tools", { count: run.tool_calls.length })}
                  </summary>
                  <ul className="body-small">
                    {run.tool_calls.map((call, index) => (
                      <li key={`${call.name}-${index}`}>
                        <strong>{call.name}</strong> — {call.summary || call.status}
                      </li>
                    ))}
                  </ul>
                </details>
              ) : (
                <p className="body-small muted">{t("noTools")}</p>
              )}

              {run.error && (
                <p className="body-small watch-error">
                  {t("errorLabel")}: {run.error}
                </p>
              )}

              {isEditing ? (
                <div className="watch-edit">
                  <label className="label-small" htmlFor={`watch-kh-${run.id}`}>
                    {t("draftKhmer")}
                  </label>
                  <textarea
                    id={`watch-kh-${run.id}`}
                    className="text-field"
                    value={editing.khmer}
                    onChange={(event) =>
                      setEditing({ ...editing, khmer: event.target.value })
                    }
                    rows={5}
                    lang="km"
                  />
                  <label className="label-small" htmlFor={`watch-en-${run.id}`}>
                    {t("draftEnglish")}
                  </label>
                  <textarea
                    id={`watch-en-${run.id}`}
                    className="text-field"
                    value={editing.english}
                    onChange={(event) =>
                      setEditing({ ...editing, english: event.target.value })
                    }
                    rows={4}
                    lang="en"
                  />
                  <div className="watch-actions">
                    <button
                      type="button"
                      className="btn btn--filled label-small"
                      onClick={() => void approve(run)}
                      disabled={busy !== null}
                    >
                      {busy === run.id ? t("approving") : t("saveApprove")}
                    </button>
                    <button
                      type="button"
                      className="btn btn--outline label-small"
                      onClick={() => setEditing(null)}
                      disabled={busy !== null}
                    >
                      {t("cancel")}
                    </button>
                  </div>
                </div>
              ) : (
                <>
                  <details
                    className="watch-draft"
                    open={run.status === "pending_approval"}
                  >
                    <summary className="body-small muted">{t("draft")}</summary>
                    <div className="body-small watch-draft-text assistant-md" lang="km">
                      <ReactMarkdown remarkPlugins={[remarkGfm]}>
                        {run.draft_khmer.replace(/^•\s+/gm, "- ")}
                      </ReactMarkdown>
                    </div>
                    {run.draft_english && (
                      <div className="body-small muted watch-draft-text assistant-md" lang="en">
                        <ReactMarkdown remarkPlugins={[remarkGfm]}>
                          {run.draft_english.replace(/^•\s+/gm, "- ")}
                        </ReactMarkdown>
                      </div>
                    )}
                  </details>

                  {pending ? (
                    <>
                      <div className="watch-actions">
                        <button
                          type="button"
                          className="btn btn--filled label-small"
                          onClick={() => void approve(run)}
                          disabled={busy !== null}
                        >
                          {busy === run.id && busyTarget === "public"
                            ? t("approving")
                            : t("approve")}
                        </button>
                        <button
                          type="button"
                          className="btn btn--outline label-small"
                          onClick={() => void approve(run, "exercise")}
                          disabled={busy !== null || !exerciseEnabled}
                          title={
                            exerciseEnabled ? t("approveExerciseHint") : t("exerciseUnconfigured")
                          }
                          aria-describedby={exerciseEnabled ? undefined : `watch-ex-hint-${run.id}`}
                        >
                          {busy === run.id && busyTarget === "exercise"
                            ? t("approving")
                            : t("approveExercise")}
                        </button>
                        <button
                          type="button"
                          className="btn btn--outline label-small"
                          onClick={() =>
                            setEditing({
                              id: run.id,
                              khmer: run.draft_khmer,
                              english: run.draft_english || "",
                            })
                          }
                          disabled={busy !== null}
                        >
                          {t("edit")}
                        </button>
                        <button
                          type="button"
                          className="btn btn--outline label-small"
                          onClick={() => void reject(run)}
                          disabled={busy !== null}
                        >
                          {busy === run.id ? t("rejecting") : t("reject")}
                        </button>
                      </div>
                      {!exerciseEnabled && (
                        <p className="body-small muted watch-hint" id={`watch-ex-hint-${run.id}`}>
                          {t("exerciseUnconfigured")}
                        </p>
                      )}
                    </>
                  ) : (
                    <p className="body-small muted watch-meta">
                      {run.status === "published" && run.published_at
                        ? t("publishedAt", { time: formatTime(run.published_at) })
                        : null}
                      {run.status === "published" && run.published_message_id
                        ? ` · ${t("messageId", { id: run.published_message_id })}`
                        : null}
                      {run.status === "rejected" && run.rejected_at
                        ? t("rejectedAt", { time: formatTime(run.rejected_at) })
                        : null}
                      {run.approved_by
                        ? ` · ${t("approvedBy", { officer: run.approved_by })}`
                        : null}
                    </p>
                  )}

                  {run.status === "published" && (
                    <div className="watch-proof">
                      {run.audio_sent_at && (
                        <span
                          className="voice-delivery-chip label-small"
                          title={formatTime(run.audio_sent_at)}
                        >
                          {voiceSeconds
                            ? t("voiceDeliveredIn", { seconds: voiceSeconds })
                            : t("voiceDelivered")}
                        </span>
                      )}
                      {run.cap_valid != null && (
                        <span
                          className={`status-pill label-small ${run.cap_valid ? "watch-status--published" : "watch-status--failed"}`}
                        >
                          {run.cap_valid ? t("capValid") : t("capFailed")}
                        </span>
                      )}
                      {run.cap_xml && (
                        <details className="watch-cap">
                          <summary className="body-small muted">{t("capShow")}</summary>
                          <pre className="watch-cap-xml mono">{run.cap_xml}</pre>
                          <button
                            type="button"
                            className="btn btn--outline btn--compact label-small"
                            onClick={() => downloadCapXml(run)}
                          >
                            {t("capDownload")}
                          </button>
                        </details>
                      )}
                      {(run.audit_hash || run.evidence_hash) && (
                        <p className="watch-audit-line mono">
                          <span className="watch-audit-label">{t("auditLabel")}</span>
                          {run.audit_hash && (
                            <>
                              <span title={run.audit_hash}>
                                {t("auditHash")} {shortHash(run.audit_hash)}
                              </span>
                              <button
                                type="button"
                                className="watch-copy-btn label-small"
                                onClick={() => void copyHash(run.audit_hash!)}
                                aria-label={t("copyHashAria")}
                              >
                                {copiedHash === run.audit_hash ? t("copied") : t("copy")}
                              </button>
                            </>
                          )}
                          {run.evidence_hash && (
                            <span title={run.evidence_hash}>
                              {t("evidenceHash")} {shortHash(run.evidence_hash)}
                            </span>
                          )}
                        </p>
                      )}
                    </div>
                  )}
                </>
              )}
            </article>
          );
        })}
      </div>
    </section>
  );
}
