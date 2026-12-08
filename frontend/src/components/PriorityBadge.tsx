"use client";

import { PriorityLevel, SecurityStatus } from "@/lib/types";

const PRIORITY_STYLES: Record<PriorityLevel, string> = {
  critical: "bg-red-500/15 text-red-600 dark:text-red-400 border-red-500/30",
  high: "bg-amber-500/15 text-amber-600 dark:text-amber-400 border-amber-500/30",
  medium: "bg-sky-500/15 text-sky-600 dark:text-sky-400 border-sky-500/30",
  low: "bg-slate-500/15 text-slate-600 dark:text-slate-400 border-slate-500/30",
};

const SECURITY_STYLES: Record<SecurityStatus, string> = {
  clean: "bg-emerald-500/15 text-emerald-600 dark:text-emerald-400 border-emerald-500/30",
  spam: "bg-orange-500/15 text-orange-600 dark:text-orange-400 border-orange-500/30",
  suspicious: "bg-amber-500/15 text-amber-600 dark:text-amber-400 border-amber-500/30",
  phishing: "bg-rose-600/20 text-rose-600 dark:text-rose-400 border-rose-600/40",
};

export function PriorityBadge({ priority }: { priority: PriorityLevel }) {
  return (
    <span
      className={`inline-flex items-center px-2 py-0.5 rounded-md text-[11px] font-semibold uppercase tracking-wider border ${PRIORITY_STYLES[priority]}`}
    >
      {priority}
    </span>
  );
}

export function SecurityBadge({ status }: { status: SecurityStatus }) {
  return (
    <span
      className={`inline-flex items-center px-2 py-0.5 rounded-md text-[11px] font-semibold uppercase tracking-wider border ${SECURITY_STYLES[status]}`}
    >
      {status}
    </span>
  );
}
