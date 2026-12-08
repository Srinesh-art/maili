"use client";

import { useCallback, useEffect, useState } from "react";
import { apiFetch } from "@/lib/api";
import { EmailDetail, SuggestedReplyItem } from "@/lib/types";
import { PriorityBadge, SecurityBadge } from "./PriorityBadge";
import {
  X,
  ShieldAlert,
  CheckCircle2,
  Sparkles,
  Info,
  Send,
  Save,
  RefreshCw,
} from "lucide-react";

const TONES = ["Professional", "Formal", "Friendly", "Concise", "Diplomatic"] as const;

export function EmailDetailModal({
  emailId,
  onClose,
}: {
  emailId: string;
  onClose: () => void;
}) {
  const [detail, setDetail] = useState<EmailDetail | null>(null);
  const [loading, setLoading] = useState(true);

  const [tone, setTone] = useState<(typeof TONES)[number]>("Professional");
  const [customInstructions, setCustomInstructions] = useState("");
  const [replyId, setReplyId] = useState<string | null>(null);
  const [recipients, setRecipients] = useState("");
  const [cc, setCc] = useState("");
  const [subject, setSubject] = useState("");
  const [bodyText, setBodyText] = useState("");
  const [replyStatus, setReplyStatus] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [composerMsg, setComposerMsg] = useState<string | null>(null);
  const [needsReauth, setNeedsReauth] = useState(false);
  const [confirmSend, setConfirmSend] = useState(false);

  const loadData = useCallback(async () => {
    setLoading(true);
    try {
      const [d, existingReplies] = await Promise.all([
        apiFetch<EmailDetail>(`/api/v1/emails/${emailId}`),
        apiFetch<SuggestedReplyItem[]>(`/api/v1/replies?email_id=${encodeURIComponent(emailId)}`),
      ]);
      setDetail(d);
      const pending = existingReplies.find((r) => r.status === "pending_approval") || existingReplies[0];
      if (pending) {
        setReplyId(pending.id);
        setRecipients(pending.recipients.join(", "));
        setCc(pending.cc.join(", "));
        setSubject(pending.subject);
        setBodyText(pending.body_text);
        setReplyStatus(pending.status);
      } else {
        setRecipients(d.sender_email);
        setCc(d.cc_recipients.join(", "));
        setSubject(d.subject.toLowerCase().startsWith("re:") ? d.subject : `Re: ${d.subject}`);
      }
    } finally {
      setLoading(false);
    }
  }, [emailId]);

  useEffect(() => {
    loadData();
  }, [loadData]);

  const handleGenerate = async () => {
    setBusy(true);
    setComposerMsg(null);
    setNeedsReauth(false);
    setConfirmSend(false);
    try {
      const res = await apiFetch<{
        id: string;
        recipients: string[];
        cc: string[];
        subject: string;
        body_text: string;
        status: string;
      }>("/api/v1/replies/generate", {
        method: "POST",
        body: JSON.stringify({
          email_id: emailId,
          tone,
          custom_instructions: customInstructions || null,
        }),
      });
      setReplyId(res.id);
      setRecipients(res.recipients.join(", "));
      setCc(res.cc.join(", "));
      setSubject(res.subject);
      setBodyText(res.body_text);
      setReplyStatus(res.status);
      setComposerMsg(`Generated ${tone} AI reply draft.`);
    } catch (err) {
      setComposerMsg(err instanceof Error ? err.message : "Failed to generate reply");
    } finally {
      setBusy(false);
    }
  };

  const handleSaveDraft = async () => {
    if (!replyId) return;
    setBusy(true);
    setComposerMsg(null);
    setNeedsReauth(false);
    try {
      const res = await apiFetch<{ status: string; provider_draft_id?: string }>(
        `/api/v1/replies/${replyId}/save-draft`,
        {
          method: "POST",
          body: JSON.stringify({
            recipients: recipients.split(",").map((s) => s.trim()).filter(Boolean),
            cc: cc.split(",").map((s) => s.trim()).filter(Boolean),
            subject,
            body_text: bodyText,
          }),
        }
      );
      setComposerMsg(
        res.provider_draft_id
          ? `Draft saved in Gmail (${res.provider_draft_id}).`
          : "Draft saved locally."
      );
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Failed to save draft";
      setComposerMsg(msg);
      if (msg.toLowerCase().includes("gmail.compose") || msg.toLowerCase().includes("reconnect gmail")) {
        setNeedsReauth(true);
      }
    } finally {
      setBusy(false);
    }
  };

  const handleSendReply = async () => {
    if (!replyId) return;
    setBusy(true);
    setComposerMsg(null);
    setNeedsReauth(false);
    try {
      const res = await apiFetch<{ gmail_message_id: string }>(
        `/api/v1/replies/${replyId}/approve-send`,
        {
          method: "POST",
          body: JSON.stringify({
            recipients: recipients.split(",").map((s) => s.trim()).filter(Boolean),
            cc: cc.split(",").map((s) => s.trim()).filter(Boolean),
            subject,
            edited_body_text: bodyText,
            comment: "Sent from AI Reply Composer",
          }),
        }
      );
      setReplyStatus("approved_sent");
      setConfirmSend(false);
      setComposerMsg(`Reply sent via Gmail (${res.gmail_message_id}).`);
      await loadData();
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Failed to send reply";
      setComposerMsg(msg);
      if (msg.toLowerCase().includes("gmail.compose") || msg.toLowerCase().includes("reconnect gmail")) {
        setNeedsReauth(true);
      }
    } finally {
      setBusy(false);
    }
  };

  const handleReconnectGmail = async () => {
    try {
      const res = await apiFetch<{ authorize_url: string }>("/api/v1/integrations/gmail/authorize");
      window.location.href = res.authorize_url;
    } catch (err) {
      setComposerMsg(err instanceof Error ? err.message : "Failed to start Gmail reauthorization");
    }
  };

  return (
    <div className="fixed inset-0 z-50 bg-black/60 backdrop-blur-sm flex items-center justify-center p-4">
      <div className="w-full max-w-4xl max-h-[90vh] overflow-y-auto rounded-2xl border border-slate-200 dark:border-slate-800 bg-white dark:bg-slate-900 shadow-2xl">
        <div className="sticky top-0 z-10 flex items-center justify-between px-6 py-4 border-b border-slate-200 dark:border-slate-800 bg-white/95 dark:bg-slate-900/95 backdrop-blur">
          <h3 className="text-base font-semibold truncate pr-4">
            {detail?.subject || "Loading email intelligence..."}
          </h3>
          <button
            onClick={onClose}
            className="p-1.5 rounded-lg hover:bg-slate-100 dark:hover:bg-slate-800"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        {loading || !detail ? (
          <div className="p-8 text-sm text-slate-400">Loading thread & AI analysis...</div>
        ) : (
          <div className="p-6 space-y-6">
            {detail.analysis && (
              <div className="rounded-xl border border-slate-200 dark:border-slate-800 p-4 bg-slate-50/60 dark:bg-slate-950/60 space-y-3">
                <div className="flex flex-wrap items-center gap-2">
                  <PriorityBadge priority={detail.analysis.priority} />
                  <SecurityBadge status={detail.analysis.security_status} />
                  <span className="text-xs px-2 py-0.5 rounded bg-indigo-500/10 text-indigo-500 font-medium">
                    {detail.analysis.primary_category}
                  </span>
                  <span className="text-xs text-slate-500 ml-auto">
                    Confidence: {(detail.analysis.confidence * 100).toFixed(0)}%
                  </span>
                </div>

                {detail.analysis.security_status !== "clean" && (
                  <div className="rounded-lg border border-rose-500/40 bg-rose-500/10 p-3 text-xs text-rose-500 flex items-start gap-2">
                    <ShieldAlert className="h-4 w-4 shrink-0 mt-0.5" />
                    <div>
                      <p className="font-semibold">Security Quarantine Active</p>
                      <p>{detail.analysis.security_reasons.join(" · ")}</p>
                    </div>
                  </div>
                )}

                <div className="grid grid-cols-1 md:grid-cols-3 gap-3 text-xs">
                  <div className="rounded-lg border border-slate-200 dark:border-slate-800 p-3">
                    <div className="font-semibold flex items-center gap-1.5 mb-1.5 text-emerald-500">
                      <CheckCircle2 className="h-3.5 w-3.5" /> Confirmed Facts
                    </div>
                    <ul className="space-y-1 text-slate-600 dark:text-slate-300 list-disc pl-4">
                      {detail.analysis.confirmed_facts.map((f, i) => (
                        <li key={i}>{f}</li>
                      ))}
                    </ul>
                  </div>
                  <div className="rounded-lg border border-slate-200 dark:border-slate-800 p-3">
                    <div className="font-semibold flex items-center gap-1.5 mb-1.5 text-sky-500">
                      <Info className="h-3.5 w-3.5" /> Inferred Context
                    </div>
                    <ul className="space-y-1 text-slate-600 dark:text-slate-300 list-disc pl-4">
                      {detail.analysis.inferred_info.map((f, i) => (
                        <li key={i}>{f}</li>
                      ))}
                      {detail.analysis.priority_reasons.map((r, i) => (
                        <li key={`pr-${i}`}>{r}</li>
                      ))}
                    </ul>
                  </div>
                  <div className="rounded-lg border border-slate-200 dark:border-slate-800 p-3">
                    <div className="font-semibold flex items-center gap-1.5 mb-1.5 text-indigo-500">
                      <Sparkles className="h-3.5 w-3.5" /> AI Recommendations
                    </div>
                    <ul className="space-y-1 text-slate-600 dark:text-slate-300 list-disc pl-4">
                      {detail.analysis.ai_recommendations.map((f, i) => (
                        <li key={i}>{f}</li>
                      ))}
                    </ul>
                  </div>
                </div>
              </div>
            )}

            <div className="space-y-3">
              {detail.attachments && detail.attachments.length > 0 && (
                <div className="rounded-xl border border-slate-200 dark:border-slate-800 p-3 text-xs flex flex-wrap items-center gap-2">
                  <span className="font-semibold text-slate-500">Attachments:</span>
                  {detail.attachments.map((att, idx) => (
                    <span
                      key={idx}
                      className="px-2 py-1 rounded-md bg-slate-100 dark:bg-slate-800 text-slate-700 dark:text-slate-300"
                    >
                      {att.name} ({Math.round(att.size / 1024)} KB)
                    </span>
                  ))}
                </div>
              )}
              <h4 className="text-xs font-semibold uppercase tracking-wider text-slate-500">
                Conversation Thread ({detail.thread.length || 1})
              </h4>
              {(detail.thread.length > 0 ? detail.thread : [detail]).map((m) => (
                <div
                  key={m.id}
                  className="rounded-xl border border-slate-200 dark:border-slate-800 p-4 space-y-2"
                >
                  <div className="flex items-center justify-between text-xs text-slate-500">
                    <span className="font-medium text-slate-900 dark:text-slate-100">
                      {m.sender_name} &lt;{m.sender_email}&gt;
                    </span>
                    <span>{new Date(m.received_at).toLocaleString()}</span>
                  </div>
                  <pre className="whitespace-pre-wrap font-sans text-sm text-slate-700 dark:text-slate-300 leading-relaxed">
                    {m.body_text}
                  </pre>
                </div>
              ))}
            </div>

            {/* AI Reply Composer */}
            {detail.analysis?.security_status !== "phishing" &&
              detail.analysis?.security_status !== "spam" && (
                <div className="rounded-xl border border-indigo-500/30 bg-slate-50/70 dark:bg-slate-950/70 p-4 space-y-3 text-xs">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <h4 className="text-sm font-semibold flex items-center gap-1.5">
                      <Sparkles className="h-4 w-4 text-indigo-500" />
                      AI-Assisted Gmail Reply Composer
                    </h4>
                    <div className="flex items-center gap-2">
                      <select
                        value={tone}
                        onChange={(e) => setTone(e.target.value as (typeof TONES)[number])}
                        className="rounded-lg border border-slate-300 dark:border-slate-700 bg-white dark:bg-slate-900 px-2.5 py-1.5"
                      >
                        {TONES.map((t) => (
                          <option key={t} value={t}>
                            Tone: {t}
                          </option>
                        ))}
                      </select>
                      <button
                        onClick={handleGenerate}
                        disabled={busy}
                        className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-indigo-600 hover:bg-indigo-500 text-white font-medium disabled:opacity-50"
                      >
                        {replyId ? (
                          <>
                            <RefreshCw className="h-3.5 w-3.5" /> Regenerate
                          </>
                        ) : (
                          <>
                            <Sparkles className="h-3.5 w-3.5" /> Generate AI Reply
                          </>
                        )}
                      </button>
                    </div>
                  </div>

                  <input
                    value={customInstructions}
                    onChange={(e) => setCustomInstructions(e.target.value)}
                    placeholder="Custom instructions (e.g., 'Acknowledge receipt and ask for budget breakdown by Friday')"
                    className="w-full rounded-lg border border-slate-300 dark:border-slate-700 bg-white dark:bg-slate-900 px-3 py-1.5"
                  />

                  <div className="grid grid-cols-1 md:grid-cols-2 gap-2">
                    <div>
                      <label className="block text-[11px] font-medium text-slate-500 mb-1">
                        To (Recipient)
                      </label>
                      <input
                        value={recipients}
                        onChange={(e) => setRecipients(e.target.value)}
                        className="w-full rounded-lg border border-slate-300 dark:border-slate-700 bg-white dark:bg-slate-900 px-3 py-1.5"
                      />
                    </div>
                    <div>
                      <label className="block text-[11px] font-medium text-slate-500 mb-1">
                        Subject
                      </label>
                      <input
                        value={subject}
                        onChange={(e) => setSubject(e.target.value)}
                        className="w-full rounded-lg border border-slate-300 dark:border-slate-700 bg-white dark:bg-slate-900 px-3 py-1.5"
                      />
                    </div>
                  </div>

                  <textarea
                    rows={6}
                    value={bodyText}
                    onChange={(e) => setBodyText(e.target.value)}
                    placeholder="Click 'Generate AI Reply' to draft a context-aware response..."
                    className="w-full rounded-lg border border-slate-300 dark:border-slate-700 bg-white dark:bg-slate-900 px-3 py-2 text-sm"
                  />

                  {composerMsg && (
                    <div className="rounded-lg border border-indigo-500/30 bg-indigo-500/10 px-3 py-2 flex items-center justify-between gap-2">
                      <span>{composerMsg}</span>
                      {needsReauth && (
                        <button
                          onClick={handleReconnectGmail}
                          className="px-2.5 py-1 rounded bg-indigo-600 text-white font-medium shrink-0"
                        >
                          Reconnect Gmail
                        </button>
                      )}
                    </div>
                  )}

                  {replyId && replyStatus !== "approved_sent" && (
                    <div className="flex flex-wrap items-center gap-2 pt-1">
                      <button
                        onClick={handleSaveDraft}
                        disabled={busy || !bodyText.trim()}
                        className="inline-flex items-center gap-1.5 px-3 py-2 rounded-lg border border-slate-300 dark:border-slate-700 hover:bg-slate-100 dark:hover:bg-slate-800 font-medium disabled:opacity-50"
                      >
                        <Save className="h-3.5 w-3.5" />
                        Save Draft
                      </button>

                      {!confirmSend ? (
                        <button
                          onClick={() => setConfirmSend(true)}
                          disabled={busy || !bodyText.trim()}
                          className="inline-flex items-center gap-1.5 px-4 py-2 rounded-lg bg-emerald-600 hover:bg-emerald-500 text-white font-medium disabled:opacity-50"
                        >
                          <Send className="h-3.5 w-3.5" />
                          Send Reply
                        </button>
                      ) : (
                        <div className="flex items-center gap-2">
                          <span className="text-amber-500 font-semibold">
                            Confirm sending to {recipients}?
                          </span>
                          <button
                            onClick={handleSendReply}
                            disabled={busy}
                            className="px-3 py-1.5 rounded-lg bg-emerald-600 hover:bg-emerald-500 text-white font-semibold"
                          >
                            Confirm & Send Now
                          </button>
                          <button
                            onClick={() => setConfirmSend(false)}
                            className="px-2.5 py-1.5 rounded-lg border border-slate-300 dark:border-slate-700"
                          >
                            Cancel
                          </button>
                        </div>
                      )}
                    </div>
                  )}
                </div>
              )}
          </div>
        )}
      </div>
    </div>
  );
}
