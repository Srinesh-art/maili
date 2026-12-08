"use client";

import React, { useCallback, useEffect, useState } from "react";
import { apiFetch } from "@/lib/api";
import {
  AlertItem,
  AuditLogItem,
  CategoryMapping,
  CommitmentItem,
  DailyReport,
  DashboardOverview,
  EmailListItem,
  IntegrationStatus,
  MeetingItem,
  SuggestedReplyItem,
  User,
} from "@/lib/types";
import { PriorityBadge, SecurityBadge } from "./PriorityBadge";
import { EmailDetailModal } from "./EmailDetailModal";
import { useTheme } from "./ThemeProvider";
import {
  Activity,
  AlertTriangle,
  Bell,
  Calendar,
  CheckSquare,
  FileText,
  Inbox,
  LogOut,
  Mail,
  Moon,
  RefreshCw,
  Send,
  Settings,
  ShieldCheck,
  Sun,
  XCircle,
} from "lucide-react";

type TabId =
  | "overview"
  | "emails"
  | "decisions"
  | "replies"
  | "commitments"
  | "meetings"
  | "report"
  | "audit"
  | "integrations";

const SSE_URL =
  process.env.NEXT_PUBLIC_SSE_URL || "http://localhost:8000/api/v1/events/stream";

export function ExecutiveDashboard({
  user,
  onLogout,
}: {
  user: User;
  onLogout: () => void;
}) {
  const { theme, toggleTheme } = useTheme();
  const [activeTab, setActiveTab] = useState<TabId>("overview");
  const [sseConnected, setSseConnected] = useState(false);
  const [selectedEmailId, setSelectedEmailId] = useState<string | null>(null);
  const [banner, setBanner] = useState<string | null>(null);

  const [overview, setOverview] = useState<DashboardOverview | null>(null);
  const [emails, setEmails] = useState<EmailListItem[]>([]);
  const [replies, setReplies] = useState<SuggestedReplyItem[]>([]);
  const [commitments, setCommitments] = useState<CommitmentItem[]>([]);
  const [meetings, setMeetings] = useState<MeetingItem[]>([]);
  const [report, setReport] = useState<DailyReport | null>(null);
  const [alerts, setAlerts] = useState<AlertItem[]>([]);
  const [auditLogs, setAuditLogs] = useState<AuditLogItem[]>([]);
  const [categories, setCategories] = useState<CategoryMapping[]>([]);
  const [integrations, setIntegrations] = useState<IntegrationStatus | null>(null);

  // Editable draft state keyed by reply.id
  const [draftEdits, setDraftEdits] = useState<
    Record<string, { subject: string; body_text: string; recipients: string }>
  >({});

  // Mailbox filter state
  const [mailboxFolder, setMailboxFolder] = useState<string>("All");
  const [mailboxReadFilter, setMailboxReadFilter] = useState<string>("all");
  const [mailboxCategoryFilter, setMailboxCategoryFilter] = useState<string>("all");
  const [mailboxPriorityFilter, setMailboxPriorityFilter] = useState<string>("all");
  const [mailboxSearch, setMailboxSearch] = useState<string>("");


  const loadAll = useCallback(async () => {
    try {
      const [ov, em, rep, com, mt, dr, al, au, cat, integ] = await Promise.all([
        apiFetch<DashboardOverview>("/api/v1/dashboard/overview"),
        apiFetch<EmailListItem[]>("/api/v1/emails"),
        apiFetch<SuggestedReplyItem[]>("/api/v1/replies"),
        apiFetch<CommitmentItem[]>("/api/v1/commitments"),
        apiFetch<MeetingItem[]>("/api/v1/meetings"),
        apiFetch<DailyReport>("/api/v1/dashboard/daily-report"),
        apiFetch<AlertItem[]>("/api/v1/alerts"),
        apiFetch<AuditLogItem[]>("/api/v1/audit-logs"),
        apiFetch<CategoryMapping[]>("/api/v1/categories"),
        apiFetch<IntegrationStatus>("/api/v1/integrations/status"),
      ]);
      setOverview(ov);
      setEmails(em);
      setReplies(rep);
      setCommitments(com);
      setMeetings(mt);
      setReport(dr);
      setAlerts(al);
      setAuditLogs(au);
      setCategories(cat);
      setIntegrations(integ);

      const editMap: Record<string, { subject: string; body_text: string; recipients: string }> = {};
      for (const r of rep) {
        editMap[r.id] = {
          subject: r.subject,
          body_text: r.body_text,
          recipients: r.recipients.join(", "),
        };
      }
      setDraftEdits(editMap);
    } catch (err) {
      setBanner(err instanceof Error ? err.message : "Failed to load dashboard data");
    }
  }, []);

  useEffect(() => {
    loadAll();
  }, [loadAll]);

  // Real-time authenticated SSE listener: fetches short-lived scoped stream token first
  useEffect(() => {
    if (user.role === "viewer") {
      return;
    }
    let es: EventSource | null = null;
    let cancelled = false;

    const connectSse = async () => {
      try {
        const res = await apiFetch<{ stream_token: string }>("/api/v1/auth/stream-token", {
          method: "POST",
          credentials: "include",
        });
        if (cancelled) return;
        es = new EventSource(`${SSE_URL}?stream_token=${encodeURIComponent(res.stream_token)}`, {
          withCredentials: true,
        });
        es.addEventListener("connected", () => setSseConnected(true));
        const onUpdate = () => {
          loadAll();
        };
        es.addEventListener("email_processed", onUpdate);
        es.addEventListener("email_quarantined", onUpdate);
        es.addEventListener("email_updated", onUpdate);
        es.addEventListener("reply_sent", onUpdate);
        es.addEventListener("reply_rejected", onUpdate);
        es.addEventListener("commitment_updated", onUpdate);
        es.addEventListener("meeting_updated", onUpdate);
        es.onerror = () => setSseConnected(false);
      } catch {
        setSseConnected(false);
      }
    };

    connectSse();
    return () => {
      cancelled = true;
      es?.close();
    };
  }, [loadAll, user.role]);

  const handleApproveSend = async (replyId: string) => {
    const edit = draftEdits[replyId];
    if (!edit) return;
    try {
      await apiFetch(`/api/v1/replies/${replyId}/approve-send`, {
        method: "POST",
        body: JSON.stringify({
          subject: edit.subject,
          edited_body_text: edit.body_text,
          recipients: edit.recipients
            .split(",")
            .map((s) => s.trim())
            .filter(Boolean),
          comment: "Approved from Executive Dashboard",
        }),
      });
      setBanner("Sending is disabled. Copy the suggested reply into Gmail manually.");
      loadAll();
    } catch (err) {
      setBanner(err instanceof Error ? err.message : "Failed to send reply");
    }
  };

  const handleRejectDraft = async (replyId: string) => {
    try {
      await apiFetch(`/api/v1/replies/${replyId}/reject`, {
        method: "POST",
        body: JSON.stringify({ comment: "Rejected from Executive Dashboard" }),
      });
      setBanner("Draft rejected.");
      loadAll();
    } catch (err) {
      setBanner(err instanceof Error ? err.message : "Failed to reject draft");
    }
  };

  const handleCommitmentStatus = async (id: string, status: string) => {
    try {
      await apiFetch(`/api/v1/commitments/${id}`, {
        method: "PATCH",
        body: JSON.stringify({ status }),
      });
      loadAll();
    } catch (err) {
      setBanner(err instanceof Error ? err.message : "Failed to update commitment");
    }
  };

  const handleConfirmMeeting = async (meetingId: string, selectedStartIso?: string) => {
    try {
      await apiFetch(`/api/v1/meetings/${meetingId}/confirm-and-create`, {
        method: "POST",
        body: JSON.stringify({
          selected_start_iso: selectedStartIso,
          comment: "Confirmed by CEO",
        }),
      });
      setBanner("Google Calendar event created.");
      loadAll();
    } catch (err) {
      setBanner(err instanceof Error ? err.message : "Failed to create calendar event");
    }
  };


  const handleReconcile = async () => {
    try {
      const res = await apiFetch<{ discovered?: number; queued?: number; added?: number; queued_jobs?: number; full_sync?: boolean }>(
        "/api/v1/integrations/gmail/reconcile",
        { method: "POST" }
      );
      setBanner(`Gmail sync complete. ${res.added ?? res.discovered ?? 0} new message(s) found; ${res.queued_jobs ?? res.queued ?? 0} queued for analysis.`);
      loadAll();
    } catch (err) {
      setBanner(err instanceof Error ? err.message : "Reconciliation failed");
    }
  };

  const handleConnectProvider = async (provider: "google" | "gmail") => {
    try {
      const res = await apiFetch<{ authorize_url: string }>(
        `/api/v1/integrations/${provider}/authorize`
      );
      window.location.href = res.authorize_url;
    } catch (err) {
      setBanner(err instanceof Error ? err.message : `Failed to start ${provider} OAuth`);
    }
  };

  const handleDisconnectProvider = async (provider: "google" | "gmail") => {
    try {
      await apiFetch(`/api/v1/integrations/${provider}`, { method: "DELETE" });
      setBanner(`${provider} integration disconnected.`);
      loadAll();
    } catch (err) {
      setBanner(err instanceof Error ? err.message : `Failed to disconnect ${provider}`);
    }
  };

  const handleMarkRead = async (emailId: string, isRead: boolean) => {
    try {
      await apiFetch(`/api/v1/emails/${emailId}/read`, {
        method: "PATCH",
        body: JSON.stringify({ is_read: isRead }),
      });
      loadAll();
    } catch (err) {
      setBanner(err instanceof Error ? err.message : "Failed to update read state");
    }
  };

  const handleArchiveEmail = async (emailId: string, currentFolder: string) => {
    const nextFolder = currentFolder === "Archived" ? "Inbox" : "Archived";
    try {
      await apiFetch(`/api/v1/emails/${emailId}/move`, {
        method: "PATCH",
        body: JSON.stringify({ folder: nextFolder }),
      });
      setBanner(`Updated local mailbox view to ${nextFolder}.`);
      loadAll();
    } catch (err) {
      setBanner(err instanceof Error ? err.message : "Failed to move email");
    }
  };

  const navItems: Array<{ id: TabId; label: string; icon: React.ReactNode; badge?: number }> = [
    { id: "overview", label: "Overview", icon: <Activity className="h-4 w-4" /> },
    { id: "emails", label: "Important Emails", icon: <Inbox className="h-4 w-4" />, badge: emails.length },
    {
      id: "decisions",
      label: "Decision Center",
      icon: <AlertTriangle className="h-4 w-4" />,
      badge: overview?.pending_decisions,
    },
    {
      id: "replies",
      label: "Pending Replies",
      icon: <Mail className="h-4 w-4" />,
      badge: overview?.pending_replies,
    },
    {
      id: "commitments",
      label: "Commitment Tracker",
      icon: <CheckSquare className="h-4 w-4" />,
      badge: commitments.filter((c) => c.status !== "Completed" && c.status !== "Cancelled").length,
    },
    { id: "meetings", label: "Meetings", icon: <Calendar className="h-4 w-4" />, badge: meetings.length },
    { id: "report", label: "Daily Executive Report", icon: <FileText className="h-4 w-4" /> },
    { id: "audit", label: "Activity & Audit Logs", icon: <ShieldCheck className="h-4 w-4" /> },
    { id: "integrations", label: "Integrations & Rules", icon: <Settings className="h-4 w-4" /> },
  ];

  const decisionEmails = emails.filter(
    (e) => e.analysis?.ceo_decision_required && e.analysis?.security_status === "clean"
  );
  const pendingRepliesList = replies.filter((r) => r.status === "pending_approval");

  return (
    <div className="min-h-screen flex bg-slate-50 dark:bg-slate-950 text-slate-900 dark:text-slate-100">
      {/* Sidebar */}
      <aside className="w-64 shrink-0 border-r border-slate-200 dark:border-slate-800 bg-white dark:bg-slate-900 flex flex-col">
        <div className="px-5 py-4 border-b border-slate-200 dark:border-slate-800 flex items-center gap-2.5">
          <div className="h-8 w-8 rounded-lg bg-indigo-600 flex items-center justify-center text-white">
            <ShieldCheck className="h-4 w-4" />
          </div>
          <div>
            <div className="text-sm font-semibold tracking-tight">AIC RAISE</div>
            <div className="text-[11px] text-slate-500 dark:text-slate-400">
              Executive Intelligence
            </div>
          </div>
        </div>

        <nav className="flex-1 p-3 space-y-1 overflow-y-auto">
          {navItems.map((item) => (
            <button
              key={item.id}
              onClick={() => setActiveTab(item.id)}
              className={`w-full flex items-center justify-between px-3 py-2 rounded-lg text-xs font-medium transition ${
                activeTab === item.id
                  ? "bg-indigo-600 text-white"
                  : "text-slate-600 dark:text-slate-300 hover:bg-slate-100 dark:hover:bg-slate-800"
              }`}
            >
              <span className="flex items-center gap-2.5">
                {item.icon}
                {item.label}
              </span>
              {typeof item.badge === "number" && item.badge > 0 && (
                <span
                  className={`px-1.5 py-0.5 rounded-full text-[10px] ${
                    activeTab === item.id
                      ? "bg-white/20 text-white"
                      : "bg-slate-200 dark:bg-slate-800 text-slate-600 dark:text-slate-300"
                  }`}
                >
                  {item.badge}
                </span>
              )}
            </button>
          ))}
        </nav>

        <div className="p-4 border-t border-slate-200 dark:border-slate-800 space-y-2 text-xs">
          <div className="flex items-center justify-between">
            <span className="text-slate-500">Live Stream</span>
            <span
              className={`inline-flex items-center gap-1.5 font-medium ${
                sseConnected ? "text-emerald-500" : "text-amber-500"
              }`}
            >
              <span
                className={`h-2 w-2 rounded-full ${
                  sseConnected ? "bg-emerald-500 animate-pulse" : "bg-amber-500"
                }`}
              />
              {sseConnected ? "Connected" : "Reconnecting"}
            </span>
          </div>
          <div className="pt-1 flex items-center justify-between">
            <div className="truncate">
              <div className="font-medium truncate">{user.full_name}</div>
              <div className="text-[11px] text-slate-500 uppercase">{user.role}</div>
            </div>
            <button
              onClick={onLogout}
              className="p-1.5 rounded-lg hover:bg-slate-100 dark:hover:bg-slate-800 text-slate-500"
              title="Sign Out"
            >
              <LogOut className="h-4 w-4" />
            </button>
          </div>
        </div>
      </aside>

      {/* Main Content */}
      <main className="flex-1 flex flex-col min-w-0">
        <header className="h-14 px-6 border-b border-slate-200 dark:border-slate-800 bg-white dark:bg-slate-900 flex items-center justify-between">
          <div className="flex items-center gap-3">
            <h1 className="text-sm font-semibold">
              {navItems.find((n) => n.id === activeTab)?.label}
            </h1>
          </div>
          <div className="flex items-center gap-3">
            {integrations && (
              <span className="hidden md:inline-flex items-center gap-2 text-[11px] px-2.5 py-1 rounded-full border border-slate-200 dark:border-slate-800 text-slate-500">
                Gmail: {integrations.gmail?.mode || "unknown"} | Google Calendar: {integrations.google.mode} | AI: {integrations.ai.provider}
              </span>
            )}
            <button
              onClick={handleReconcile}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg border border-slate-200 dark:border-slate-700 text-xs font-medium hover:bg-slate-100 dark:hover:bg-slate-800"
            >
              <RefreshCw className="h-3.5 w-3.5" />
              Sync Gmail
            </button>
            <button
              onClick={toggleTheme}
              className="p-1.5 rounded-lg border border-slate-200 dark:border-slate-700 hover:bg-slate-100 dark:hover:bg-slate-800"
              aria-label="Toggle theme"
            >
              {theme === "dark" ? <Sun className="h-4 w-4" /> : <Moon className="h-4 w-4" />}
            </button>
          </div>
        </header>

        {banner && (
          <div className="mx-6 mt-4 rounded-xl border border-indigo-500/30 bg-indigo-500/10 px-4 py-2.5 text-xs flex items-center justify-between">
            <span>{banner}</span>
            <button onClick={() => setBanner(null)} className="text-slate-400 hover:text-slate-200">
              Dismiss
            </button>
          </div>
        )}

        <div className="p-6 space-y-6 overflow-y-auto flex-1">
          {/* A. OVERVIEW */}
          {activeTab === "overview" && overview && (
            <div className="space-y-6">
              <div className="grid grid-cols-2 md:grid-cols-4 gap-4">
                {[
                  { label: "Emails Processed", value: overview.total_emails_processed },
                  { label: "Received Today", value: overview.emails_received_today ?? 0 },
                  { label: "Requiring Action", value: overview.emails_requiring_action ?? 0 },
                  { label: "Critical Emails", value: overview.critical_emails, accent: "text-red-500" },
                  { label: "High Priority", value: overview.high_priority_emails, accent: "text-amber-500" },
                  { label: "Pending Replies", value: overview.pending_replies, accent: "text-indigo-500" },
                  { label: "Pending Decisions", value: overview.pending_decisions },
                  { label: "Meetings Identified", value: overview.meetings_identified ?? 0 },
                ].map((kpi) => (
                  <div
                    key={kpi.label}
                    className="rounded-xl border border-slate-200 dark:border-slate-800 bg-white dark:bg-slate-900 p-4"
                  >
                    <div className="text-xs text-slate-500 dark:text-slate-400">{kpi.label}</div>
                    <div className={`text-2xl font-semibold mt-1 ${kpi.accent || ""}`}>
                      {kpi.value}
                    </div>
                  </div>
                ))}
              </div>

              <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
                <div className="rounded-xl border border-slate-200 dark:border-slate-800 bg-white dark:bg-slate-900 p-5 space-y-3">
                  <div className="flex items-center justify-between">
                    <h2 className="text-sm font-semibold flex items-center gap-2">
                      <Bell className="h-4 w-4 text-red-500" /> Urgent Escalation Alerts
                    </h2>
                    <span className="text-xs text-slate-500">{alerts.length} alerts</span>
                  </div>
                  {alerts.length === 0 ? (
                    <p className="text-xs text-slate-500">No urgent alerts yet.</p>
                  ) : (
                    <div className="space-y-2.5">
                      {alerts.slice(0, 5).map((a) => (
                        <div
                          key={a.id}
                          className="rounded-lg border border-slate-200 dark:border-slate-800 p-3 text-xs space-y-1"
                        >
                          <div className="flex items-center justify-between">
                            <span className="font-semibold">{a.title}</span>
                            <PriorityBadge priority={a.priority} />
                          </div>
                          <pre className="whitespace-pre-wrap font-sans text-slate-500 dark:text-slate-400">
                            {a.summary}
                          </pre>
                        </div>
                      ))}
                    </div>
                  )}
                </div>

                <div className="rounded-xl border border-slate-200 dark:border-slate-800 bg-white dark:bg-slate-900 p-5 space-y-3">
                  <h2 className="text-sm font-semibold">Recent Important Communications</h2>
                  <div className="space-y-2.5">
                    {emails.slice(0, 5).map((e) => (
                      <button
                        key={e.id}
                        onClick={() => setSelectedEmailId(e.id)}
                        className="w-full text-left rounded-lg border border-slate-200 dark:border-slate-800 p-3 hover:border-indigo-500/50 transition space-y-1"
                      >
                        <div className="flex items-center justify-between gap-2">
                          <span className="text-xs font-semibold truncate">{e.subject}</span>
                          {e.analysis && <PriorityBadge priority={e.analysis.priority} />}
                        </div>
                        <div className="text-[11px] text-slate-500 flex items-center justify-between">
                          <span>
                            {e.sender_name} ({e.analysis?.organization || e.sender_email})
                          </span>
                          <span>{e.analysis?.primary_category}</span>
                        </div>
                      </button>
                    ))}
                  </div>
                </div>
              </div>
            </div>
          )}

          {/* B. IMPORTANT EMAILS / CONNECTED GMAIL MAILBOX */}
          {activeTab === "emails" && (
            <div className="space-y-4">
              <div className="flex flex-wrap items-center gap-2 text-xs">
                {["All", "Inbox", "Sent", "Archived"].map((f) => (
                  <button
                    key={f}
                    onClick={() => setMailboxFolder(f)}
                    className={`px-3 py-1.5 rounded-lg border font-medium ${
                      mailboxFolder === f
                        ? "bg-indigo-600 text-white border-indigo-600"
                        : "border-slate-300 dark:border-slate-700"
                    }`}
                  >
                    {f}
                  </button>
                ))}
                <select
                  value={mailboxReadFilter}
                  onChange={(e) => setMailboxReadFilter(e.target.value)}
                  className="rounded-lg border border-slate-300 dark:border-slate-700 bg-white dark:bg-slate-900 px-2.5 py-1.5"
                >
                  <option value="all">All Read States</option>
                  <option value="unread">Unread Only</option>
                  <option value="read">Read Only</option>
                </select>
                <select
                  value={mailboxPriorityFilter}
                  onChange={(e) => setMailboxPriorityFilter(e.target.value)}
                  className="rounded-lg border border-slate-300 dark:border-slate-700 bg-white dark:bg-slate-900 px-2.5 py-1.5"
                >
                  <option value="all">All Priorities</option>
                  <option value="critical">Critical</option>
                  <option value="high">High</option>
                  <option value="medium">Medium</option>
                  <option value="low">Low</option>
                </select>
                <select
                  value={mailboxCategoryFilter}
                  onChange={(e) => setMailboxCategoryFilter(e.target.value)}
                  className="rounded-lg border border-slate-300 dark:border-slate-700 bg-white dark:bg-slate-900 px-2.5 py-1.5"
                >
                  <option value="all">All Categories</option>
                  {categories.map((c) => (
                    <option key={c.id} value={c.name}>
                      {c.name}
                    </option>
                  ))}
                </select>
                <input
                  value={mailboxSearch}
                  onChange={(e) => setMailboxSearch(e.target.value)}
                  placeholder="Search sender or subject..."
                  className="ml-auto rounded-lg border border-slate-300 dark:border-slate-700 bg-transparent px-3 py-1.5 min-w-52"
                />
              </div>

              <div className="rounded-xl border border-slate-200 dark:border-slate-800 bg-white dark:bg-slate-900 overflow-hidden">
                <table className="w-full text-left text-xs">
                  <thead className="border-b border-slate-200 dark:border-slate-800 text-slate-500 bg-slate-50 dark:bg-slate-950/40">
                    <tr>
                      <th className="py-3 px-4">Sender / Org</th>
                      <th className="py-3 px-4">Subject</th>
                      <th className="py-3 px-4">Category</th>
                      <th className="py-3 px-4">Priority</th>
                      <th className="py-3 px-4">Mailbox State</th>
                      <th className="py-3 px-4">Actions</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-200 dark:divide-slate-800">
                    {emails
                      .filter((e) => {
                        if (mailboxFolder !== "All") {
                          if (mailboxFolder === "Sent") {
                            if (e.direction !== "outgoing" && e.mailbox_folder !== "Sent") return false;
                          } else if (e.mailbox_folder !== mailboxFolder) {
                            return false;
                          }
                        }
                        if (mailboxReadFilter === "unread" && e.is_read) return false;
                        if (mailboxReadFilter === "read" && !e.is_read) return false;
                        if (
                          mailboxPriorityFilter !== "all" &&
                          e.analysis?.priority !== mailboxPriorityFilter
                        )
                          return false;
                        if (
                          mailboxCategoryFilter !== "all" &&
                          e.analysis?.primary_category !== mailboxCategoryFilter
                        )
                          return false;
                        if (mailboxSearch.trim()) {
                          const q = mailboxSearch.toLowerCase();
                          if (
                            !e.subject.toLowerCase().includes(q) &&
                            !e.sender_name.toLowerCase().includes(q) &&
                            !e.sender_email.toLowerCase().includes(q)
                          ) {
                            return false;
                          }
                        }
                        return true;
                      })
                      .map((e) => (
                        <tr
                          key={e.id}
                          onClick={() => setSelectedEmailId(e.id)}
                          className={`hover:bg-slate-50 dark:hover:bg-slate-800/50 cursor-pointer ${
                            !e.is_read ? "font-semibold" : ""
                          }`}
                        >
                          <td className="py-3 px-4">
                            <div>{e.sender_name || e.sender_email}</div>
                            <div className="text-[11px] text-slate-500 font-normal">
                              {e.analysis?.organization || e.sender_email}
                            </div>
                          </td>
                          <td className="py-3 px-4 max-w-xs truncate">
                            {!e.is_read && (
                              <span className="inline-block h-2 w-2 rounded-full bg-indigo-500 mr-2" />
                            )}
                            {e.subject}
                          </td>
                          <td className="py-3 px-4 font-normal">
                            {e.analysis?.primary_category || "—"}
                          </td>
                          <td className="py-3 px-4">
                            {e.analysis ? <PriorityBadge priority={e.analysis.priority} /> : "—"}
                          </td>
                          <td className="py-3 px-4 font-normal">
                            <span className="px-2 py-0.5 rounded bg-slate-100 dark:bg-slate-800 text-[11px]">
                              {e.mailbox_folder === "Archived" ? "Archived (local)" : "Inbox"}
                            </span>
                            {e.analysis && e.analysis.security_status !== "clean" && (
                              <span className="ml-1">
                                <SecurityBadge status={e.analysis.security_status} />
                              </span>
                            )}
                          </td>
                          <td
                            className="py-3 px-4 font-normal space-x-2"
                            onClick={(ev) => ev.stopPropagation()}
                          >
                            <button
                              onClick={() => handleMarkRead(e.id, !e.is_read)}
                              className="px-2 py-1 rounded border border-slate-300 dark:border-slate-700 text-[11px]"
                            >
                              {e.is_read ? "Unread" : "Read"}
                            </button>
                            <button
                              onClick={() => handleArchiveEmail(e.id, e.mailbox_folder)}
                              className="px-2 py-1 rounded border border-slate-300 dark:border-slate-700 text-[11px]"
                            >
                              {e.mailbox_folder === "Archived" ? "Unarchive" : "Archive"}
                            </button>
                          </td>
                        </tr>
                      ))}
                  </tbody>
                </table>
              </div>
            </div>
          )}

          {/* C. DECISION CENTER */}
          {activeTab === "decisions" && (
            <div className="space-y-4">
              {decisionEmails.length === 0 ? (
                <div className="rounded-xl border border-slate-200 dark:border-slate-800 bg-white dark:bg-slate-900 p-8 text-xs text-slate-500">
                  No pending CEO decisions right now.
                </div>
              ) : (
                decisionEmails.map((e) => (
                  <div
                    key={e.id}
                    className="rounded-xl border border-slate-200 dark:border-slate-800 bg-white dark:bg-slate-900 p-5 space-y-2"
                  >
                    <div className="flex items-center justify-between">
                      <div className="flex items-center gap-2">
                        {e.analysis && <PriorityBadge priority={e.analysis.priority} />}
                        <h3 className="text-sm font-semibold">{e.subject}</h3>
                      </div>
                      <button
                        onClick={() => setSelectedEmailId(e.id)}
                        className="text-xs text-indigo-500 hover:underline"
                      >
                        Inspect Full Thread
                      </button>
                    </div>
                    <p className="text-xs text-slate-500">
                      From: {e.sender_name} ({e.analysis?.organization || e.sender_email})
                    </p>
                    <p className="text-xs">
                      <span className="font-semibold">Required Action:</span>{" "}
                      {e.analysis?.required_action || e.analysis?.main_purpose}
                    </p>
                    {e.analysis?.priority_reasons && (
                      <p className="text-[11px] text-slate-500">
                        Reason: {e.analysis.priority_reasons.join(" · ")}
                      </p>
                    )}
                  </div>
                ))
              )}
            </div>
          )}

          {/* D. PENDING REPLIES (APPROVAL WORKFLOW) */}
          {activeTab === "replies" && (
            <div className="space-y-5">
              {pendingRepliesList.length === 0 ? (
                <div className="rounded-xl border border-slate-200 dark:border-slate-800 bg-white dark:bg-slate-900 p-8 text-xs text-slate-500">
                  All suggested replies have been reviewed.
                </div>
              ) : (
                pendingRepliesList.map((r) => {
                  const edit = draftEdits[r.id] || {
                    subject: r.subject,
                    body_text: r.body_text,
                    recipients: r.recipients.join(", "),
                  };
                  return (
                    <div
                      key={r.id}
                      className="rounded-xl border border-slate-200 dark:border-slate-800 bg-white dark:bg-slate-900 p-5 space-y-4"
                    >
                      <div className="flex items-center justify-between border-b border-slate-200 dark:border-slate-800 pb-3">
                        <div>
                          <div className="text-xs text-slate-500">
                            In reply to: {r.original_email.sender_name} &lt;
                            {r.original_email.sender_email}&gt;
                          </div>
                          <div className="text-sm font-semibold">{r.original_email.subject}</div>
                        </div>
                        {r.analysis && <PriorityBadge priority={r.analysis.priority} />}
                      </div>

                      <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
                        <div className="rounded-lg border border-slate-200 dark:border-slate-800 p-3 bg-slate-50/50 dark:bg-slate-950/50 text-xs space-y-2">
                          <div className="font-semibold text-slate-500 uppercase text-[11px]">
                            Original Email & AI Summary
                          </div>
                          <p className="text-indigo-500 font-medium">{r.analysis?.main_purpose}</p>
                          <pre className="whitespace-pre-wrap font-sans text-slate-600 dark:text-slate-300 max-h-56 overflow-y-auto">
                            {r.original_email.body_text}
                          </pre>
                        </div>

                        <div className="space-y-2.5 text-xs">
                          <div>
                            <label className="block text-[11px] font-medium text-slate-500 mb-1">
                              Recipients
                            </label>
                            <input
                              value={edit.recipients}
                              onChange={(e) =>
                                setDraftEdits((prev) => ({
                                  ...prev,
                                  [r.id]: { ...edit, recipients: e.target.value },
                                }))
                              }
                              className="w-full rounded-lg border border-slate-300 dark:border-slate-700 bg-transparent px-3 py-1.5"
                            />
                          </div>
                          <div>
                            <label className="block text-[11px] font-medium text-slate-500 mb-1">
                              Subject
                            </label>
                            <input
                              value={edit.subject}
                              onChange={(e) =>
                                setDraftEdits((prev) => ({
                                  ...prev,
                                  [r.id]: { ...edit, subject: e.target.value },
                                }))
                              }
                              className="w-full rounded-lg border border-slate-300 dark:border-slate-700 bg-transparent px-3 py-1.5"
                            />
                          </div>
                          <div>
                            <label className="block text-[11px] font-medium text-slate-500 mb-1">
                              Editable Reply Body (Requires Explicit CEO Approval)
                            </label>
                            <textarea
                              rows={6}
                              value={edit.body_text}
                              onChange={(e) =>
                                setDraftEdits((prev) => ({
                                  ...prev,
                                  [r.id]: { ...edit, body_text: e.target.value },
                                }))
                              }
                              className="w-full rounded-lg border border-slate-300 dark:border-slate-700 bg-transparent px-3 py-2"
                            />
                          </div>
                          <div className="flex items-center gap-2 pt-1">
                            <button
                              onClick={() => handleApproveSend(r.id)}
                              className="inline-flex items-center gap-1.5 px-4 py-2 rounded-lg bg-indigo-600 hover:bg-indigo-500 text-white font-medium"
                            >
                              <Send className="h-3.5 w-3.5" />
                              Approve & Send
                            </button>
                            <button
                              onClick={() => handleRejectDraft(r.id)}
                              className="inline-flex items-center gap-1.5 px-3 py-2 rounded-lg border border-slate-300 dark:border-slate-700 hover:bg-slate-100 dark:hover:bg-slate-800"
                            >
                              <XCircle className="h-3.5 w-3.5" />
                              Reject Draft
                            </button>
                          </div>
                        </div>
                      </div>
                    </div>
                  );
                })
              )}
            </div>
          )}

          {/* E. COMMITMENT TRACKER */}
          {activeTab === "commitments" && (
            <div className="rounded-xl border border-slate-200 dark:border-slate-800 bg-white dark:bg-slate-900 overflow-hidden">
              <table className="w-full text-left text-xs">
                <thead className="border-b border-slate-200 dark:border-slate-800 text-slate-500 bg-slate-50 dark:bg-slate-950/40">
                  <tr>
                    <th className="py-3 px-4">Commitment</th>
                    <th className="py-3 px-4">Organization</th>
                    <th className="py-3 px-4">Responsible</th>
                    <th className="py-3 px-4">Deadline</th>
                    <th className="py-3 px-4">Priority</th>
                    <th className="py-3 px-4">Status</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-200 dark:divide-slate-800">
                  {commitments.map((c) => (
                    <tr key={c.id}>
                      <td className="py-3 px-4">
                        <div className="font-medium">{c.title}</div>
                        <div className="text-[11px] text-slate-500">{c.description}</div>
                      </td>
                      <td className="py-3 px-4">{c.related_organization || "—"}</td>
                      <td className="py-3 px-4">{c.responsible_person || "Unassigned"}</td>
                      <td className="py-3 px-4">
                        {c.deadline ? new Date(c.deadline).toLocaleDateString() : "None"}
                      </td>
                      <td className="py-3 px-4">
                        <PriorityBadge priority={c.priority} />
                      </td>
                      <td className="py-3 px-4">
                        <select
                          value={c.status}
                          onChange={(e) => handleCommitmentStatus(c.id, e.target.value)}
                          className="rounded-lg border border-slate-300 dark:border-slate-700 bg-white dark:bg-slate-900 px-2 py-1 text-xs"
                        >
                          {[
                            "Pending",
                            "In Progress",
                            "Awaiting External Response",
                            "Completed",
                            "Overdue",
                            "Cancelled",
                          ].map((st) => (
                            <option key={st} value={st}>
                              {st}
                            </option>
                          ))}
                        </select>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}

          {/* F. MEETINGS */}
          {activeTab === "meetings" && (
            <div className="space-y-4">
              {meetings.map((m) => (
                <div
                  key={m.id}
                  className="rounded-xl border border-slate-200 dark:border-slate-800 bg-white dark:bg-slate-900 p-5 space-y-3"
                >
                  <div className="flex items-center justify-between">
                    <div>
                      <h3 className="text-sm font-semibold">{m.title}</h3>
                      <p className="text-xs text-slate-500">
                        Organizer: {m.organizer_email} · Duration: {m.duration_minutes}m ({m.timezone})
                      </p>
                    </div>
                    <span className="text-xs px-2.5 py-1 rounded-full bg-indigo-500/10 text-indigo-500 font-medium">
                      {m.status}
                    </span>
                  </div>

                  {m.proposed_start && (
                    <p className="text-xs">
                      <span className="font-semibold">Proposed Time:</span>{" "}
                      {new Date(m.proposed_start).toLocaleString()}
                    </p>
                  )}

                  {m.has_conflict && (
                    <div className="rounded-lg border border-amber-500/40 bg-amber-500/10 p-3 text-xs space-y-1.5">
                      <div className="font-semibold text-amber-500">
                        Calendar Conflict Detected: {m.conflicts.map((c) => c.summary).join(", ")}
                      </div>
                      {m.alternative_slots.length > 0 && (
                        <div className="flex flex-wrap gap-2 pt-1">
                          {m.alternative_slots.map((slot, idx) => (
                            <button
                              key={idx}
                              onClick={() => handleConfirmMeeting(m.id, slot.start)}
                              disabled={m.status === "event_created"}
                              className="px-2.5 py-1 rounded-md bg-white dark:bg-slate-900 border border-slate-300 dark:border-slate-700 hover:border-indigo-500 text-[11px]"
                            >
                              Use {new Date(slot.start).toLocaleString()}
                            </button>
                          ))}
                        </div>
                      )}
                    </div>
                  )}

                  {m.status !== "event_created" ? (
                    <button
                      onClick={() => handleConfirmMeeting(m.id)}
                      className="inline-flex items-center gap-1.5 px-4 py-2 rounded-lg bg-indigo-600 hover:bg-indigo-500 text-white text-xs font-medium"
                    >
                      <Calendar className="h-3.5 w-3.5" />
                      Confirm & Create Google Calendar Event
                    </button>
                  ) : (
                    <div className="text-xs text-emerald-500 font-medium">
                      Google Calendar Event Created ({m.calendar_event?.google_event_id})
                    </div>
                  )}
                </div>
              ))}
            </div>
          )}

          {/* G. DAILY EXECUTIVE REPORT */}
          {activeTab === "report" && report && (
            <div className="rounded-xl border border-slate-200 dark:border-slate-800 bg-white dark:bg-slate-900 p-6 space-y-6 text-xs">
              <div className="flex items-center justify-between border-b border-slate-200 dark:border-slate-800 pb-4">
                <div>
                  <h2 className="text-base font-semibold">AIC RAISE Daily Executive Briefing</h2>
                  <p className="text-slate-500">
                    Generated: {new Date(report.generated_at).toLocaleString()}
                  </p>
                </div>
              </div>

              <div className="grid grid-cols-1 md:grid-cols-2 gap-6">
                <section className="space-y-2">
                  <h3 className="font-semibold text-sm">1. Important Emails ({report.important_emails.length})</h3>
                  {report.important_emails.map((e) => (
                    <div key={e.id} className="p-2.5 rounded-lg border border-slate-200 dark:border-slate-800">
                      <div className="font-medium">{e.subject}</div>
                      <div className="text-slate-500">{e.sender} · {e.priority.toUpperCase()}</div>
                    </div>
                  ))}
                </section>

                <section className="space-y-2">
                  <h3 className="font-semibold text-sm">2. Pending Replies ({report.pending_replies.length})</h3>
                  {report.pending_replies.map((r) => (
                    <div key={r.reply_id} className="p-2.5 rounded-lg border border-slate-200 dark:border-slate-800">
                      <div className="font-medium">{r.subject}</div>
                      <div className="text-slate-500">To: {r.to.join(", ")}</div>
                    </div>
                  ))}
                </section>

                <section className="space-y-2">
                  <h3 className="font-semibold text-sm">3. Decisions Required ({report.decisions_required.length})</h3>
                  {report.decisions_required.map((d) => (
                    <div key={d.email_id} className="p-2.5 rounded-lg border border-slate-200 dark:border-slate-800">
                      <div className="font-medium">{d.subject}</div>
                      <div className="text-slate-500">{d.required_action}</div>
                    </div>
                  ))}
                </section>

                <section className="space-y-2">
                  <h3 className="font-semibold text-sm">4. Deadlines ({report.deadlines.length})</h3>
                  {report.deadlines.map((d) => (
                    <div key={d.id} className="p-2.5 rounded-lg border border-slate-200 dark:border-slate-800">
                      <div className="font-medium">{d.title}</div>
                      <div className="text-slate-500">
                        Due: {d.deadline ? new Date(d.deadline).toLocaleString() : "—"} · {d.status}
                      </div>
                    </div>
                  ))}
                </section>

                <section className="space-y-2">
                  <h3 className="font-semibold text-sm">5. Meeting Requests ({report.meeting_requests.length})</h3>
                  {report.meeting_requests.map((m) => (
                    <div key={m.id} className="p-2.5 rounded-lg border border-slate-200 dark:border-slate-800">
                      <div className="font-medium">{m.title}</div>
                      <div className="text-slate-500">{m.organizer_email} · {m.status}</div>
                    </div>
                  ))}
                </section>

                <section className="space-y-2">
                  <h3 className="font-semibold text-sm">6. Follow-Ups & 7. Suggested CEO Actions</h3>
                  <ul className="list-disc pl-4 space-y-1 text-slate-600 dark:text-slate-300">
                    {report.suggested_ceo_actions.map((a, i) => (
                      <li key={i}>{a}</li>
                    ))}
                  </ul>
                </section>
              </div>
            </div>
          )}

          {/* H. AUDIT LOGS */}
          {activeTab === "audit" && (
            <div className="rounded-xl border border-slate-200 dark:border-slate-800 bg-white dark:bg-slate-900 overflow-hidden">
              <table className="w-full text-left text-xs">
                <thead className="border-b border-slate-200 dark:border-slate-800 text-slate-500 bg-slate-50 dark:bg-slate-950/40">
                  <tr>
                    <th className="py-3 px-4">Timestamp</th>
                    <th className="py-3 px-4">Actor</th>
                    <th className="py-3 px-4">Event</th>
                    <th className="py-3 px-4">Summary</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-200 dark:divide-slate-800">
                  {auditLogs.map((log) => (
                    <tr key={log.id}>
                      <td className="py-2.5 px-4 text-slate-500">
                        {new Date(log.created_at).toLocaleString()}
                      </td>
                      <td className="py-2.5 px-4 uppercase text-[11px] font-medium">
                        {log.actor_type}
                      </td>
                      <td className="py-2.5 px-4 font-mono text-[11px]">{log.event_type}</td>
                      <td className="py-2.5 px-4">{log.summary}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}

          {/* INTEGRATIONS & RULES */}
          {activeTab === "integrations" && (
            <div className="space-y-6">
              {integrations && (
                <div className="grid grid-cols-1 md:grid-cols-2 gap-4 text-xs">
                  {/* Google Calendar Card */}
                  <div className="rounded-xl border border-slate-200 dark:border-slate-800 bg-white dark:bg-slate-900 p-4 space-y-2.5">
                    <div className="flex items-center justify-between">
                      <div className="font-semibold text-sm">Google Calendar</div>
                      <span className="px-2 py-0.5 rounded-full text-[10px] font-medium bg-slate-100 dark:bg-slate-800">
                        {integrations.google.mode.toUpperCase()}
                      </span>
                    </div>
                    <div>
                      Credentials:{" "}
                      {integrations.google.credentials_configured ? "Configured" : "Not configured (.env)"}
                    </div>
                    {integrations.google.connected_accounts.length > 0 ? (
                      integrations.google.connected_accounts.map((acc) => (
                        <div key={acc.id} className="rounded border border-slate-200 dark:border-slate-800 p-2 space-y-1">
                          <div className="font-medium">{acc.email}</div>
                          <div className={acc.status === "active" ? "text-emerald-500" : "text-amber-500"}>
                            Status: {acc.status.toUpperCase()}
                          </div>
                          <div className="text-[11px] text-slate-500">
                            Last Sync: {acc.last_synced_at ? new Date(acc.last_synced_at).toLocaleString() : "Never"}
                          </div>
                        </div>
                      ))
                    ) : (
                      <div className="text-slate-500">No live Google Calendar connected.</div>
                    )}
                    <div className="flex items-center gap-2 pt-1">
                      <button
                        onClick={() => handleConnectProvider("google")}
                        className="px-3 py-1.5 rounded-lg bg-indigo-600 hover:bg-indigo-500 text-white font-medium"
                      >
                        {integrations.google.connected_accounts.some((a) => a.status === "expired")
                          ? "Reconnect Google Calendar"
                          : "Connect Google Calendar"}
                      </button>
                      {integrations.google.connected_accounts.some((a) => a.status === "active") && (
                        <button
                          onClick={() => handleDisconnectProvider("google")}
                          className="px-3 py-1.5 rounded-lg border border-slate-300 dark:border-slate-700"
                        >
                          Disconnect
                        </button>
                      )}
                    </div>
                  </div>

                  {/* Gmail Drafts & Explicitly Approved Sending Card */}
                  {integrations.gmail && (
                    <div className="rounded-xl border border-slate-200 dark:border-slate-800 bg-white dark:bg-slate-900 p-4 space-y-2.5">
                      <div className="flex items-center justify-between">
                        <div className="font-semibold text-sm">Gmail ? AI Drafts & Approved Sending</div>
                        <span className="px-2 py-0.5 rounded-full text-[10px] font-medium bg-slate-100 dark:bg-slate-800">
                          {integrations.gmail.pubsub_configured ? "PUB/SUB READY" : "OAUTH ONLY"}
                        </span>
                      </div>
                      <div>
                        Credentials:{" "}
                        {integrations.gmail.credentials_configured ? "Configured" : "Not configured (.env)"}
                      </div>
                      {integrations.gmail.connected_accounts.length > 0 ? (
                        integrations.gmail.connected_accounts.map((acc) => (
                          <div key={acc.id} className="rounded border border-slate-200 dark:border-slate-800 p-2 space-y-1">
                            <div className="font-medium">{acc.email}</div>
                            <div className={acc.status === "active" ? "text-emerald-500" : "text-rose-500 font-semibold"}>
                              Status: {acc.status.toUpperCase()}
                              {acc.status === "expired" && " (Reauthorization Required)"}
                            </div>
                            <div className="text-[11px] text-slate-500">
                              Drafts & approved send: {acc.scopes?.includes("https://www.googleapis.com/auth/gmail.compose") ? "Authorized" : "Permission required ? reconnect Gmail"}
                            </div>
                            <div className="text-[11px] text-slate-500">
                              Last Sync: {acc.last_synced_at ? new Date(acc.last_synced_at).toLocaleString() : "Never"}
                            </div>
                          </div>
                        ))
                      ) : (
                        <div className="text-slate-500">No Gmail mailbox connected.</div>
                      )}
                      {integrations.gmail.watches.map((w) => (
                        <div key={w.id} className="text-[11px] text-slate-500">
                          Pub/Sub Watch: {w.status} · Expires {new Date(w.expires_at).toLocaleString()}
                        </div>
                      ))}
                      <div className="flex flex-wrap items-center gap-2 pt-1">
                        <button
                          onClick={() => handleConnectProvider("gmail")}
                          className="px-3 py-1.5 rounded-lg bg-indigo-600 hover:bg-indigo-500 text-white font-medium"
                        >
                          {integrations.gmail.connected_accounts.some((a) => a.status === "expired")
                            ? "Reconnect Gmail"
                            : integrations.gmail.connected_accounts.length > 0
                              ? "Grant / Refresh Gmail Permissions"
                              : "Connect Gmail"}
                        </button>
                        {integrations.gmail.connected_accounts.some((a) => a.status === "active") && (
                          <button
                            onClick={() => handleDisconnectProvider("gmail")}
                            className="px-3 py-1.5 rounded-lg border border-slate-300 dark:border-slate-700"
                          >
                            Disconnect
                          </button>
                        )}
                      </div>
                    </div>
                  )}

                  {/* AI Engine Card */}
                  <div className="rounded-xl border border-slate-200 dark:border-slate-800 bg-white dark:bg-slate-900 p-4 space-y-2">
                    <div className="font-semibold text-sm">AI Executive Engine</div>
                    <div>Provider: {integrations.ai.provider.toUpperCase()}</div>
                    <div>Model: {integrations.ai.model}</div>
                  </div>
                </div>
              )}

              <div className="rounded-xl border border-slate-200 dark:border-slate-800 bg-white dark:bg-slate-900 p-5 space-y-3">
                <h3 className="text-sm font-semibold">AI Email Categories</h3>
                <div className="grid grid-cols-1 md:grid-cols-2 gap-3 text-xs">
                  {categories.map((cat) => (
                    <div
                      key={cat.id}
                      className="flex items-center justify-between rounded-lg border border-slate-200 dark:border-slate-800 p-3"
                    >
                      <div>
                        <div className="font-medium">{cat.name}</div>
                        <div className="text-[11px] text-slate-500">
                          Internal category: {cat.name}
                        </div>
                      </div>

                    </div>
                  ))}
                </div>
              </div>


            </div>
          )}
        </div>
      </main>

      {selectedEmailId && (
        <EmailDetailModal emailId={selectedEmailId} onClose={() => setSelectedEmailId(null)} />
      )}
    </div>
  );
}
