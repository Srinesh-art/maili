export type PriorityLevel = "critical" | "high" | "medium" | "low";
export type SecurityStatus = "clean" | "spam" | "phishing" | "suspicious";

export interface User {
  id: string;
  email: string;
  full_name: string;
  role: string;
  is_active: boolean;
  last_login_at?: string | null;
}

export interface LoginResponse {
  access_token: string;
  token_type: string;
  expires_in_minutes: number;
  user: User;
}

export interface HealthResponse {
  status: string;
  app: string;
  environment: string;
  database: string;
  integrations: {
    gmail: { mode: string; configured: boolean };
    google_calendar: { mode: string; configured: boolean };
    ai_provider: { provider: string; model: string };
  };
}

export interface DashboardOverview {
  total_emails_processed: number;
  emails_received_today?: number;
  emails_requiring_action?: number;
  critical_emails: number;
  high_priority_emails: number;
  pending_replies: number;
  pending_approvals?: number;
  pending_decisions: number;
  upcoming_deadlines: number;
  overdue_commitments: number;
  quarantined_threats: number;
  meetings_identified?: number;
  category_distribution?: Record<string, number>;
  priority_distribution?: Record<string, number>;
  email_provider?: string;
  mailbox_label?: string;
}

export interface EmailAnalysisSummary {
  primary_category: string;
  secondary_tags: string[];
  organization?: string | null;
  main_purpose: string;
  priority: PriorityLevel;
  priority_reasons: string[];
  required_action?: string | null;
  responsible_person?: string | null;
  deadline?: string | null;
  reply_required: boolean;
  ceo_decision_required: boolean;
  escalation_required: boolean;
  suggested_action?: string | null;
  confidence: number;
  security_status: SecurityStatus;
  security_reasons: string[];
}

export interface EmailListItem {
  id: string;
  provider_message_id: string;
  sender_name: string;
  sender_email: string;
  subject: string;
  body_preview: string;
  received_at: string;
  is_read?: boolean;
  direction?: string;
  processing_status: string;
  mailbox_folder: string;
  categories: string[];
  has_attachments: boolean;
  attachments?: Array<{ name: string; content_type: string; size: number }>;
  analysis: EmailAnalysisSummary | null;
}

export interface EmailDetail {
  id: string;
  sender_name: string;
  sender_email: string;
  to_recipients: string[];
  cc_recipients: string[];
  subject: string;
  body_text: string;
  received_at: string;
  is_read?: boolean;
  attachments?: Array<{ name: string; content_type: string; size: number }>;
  mailbox_folder: string;
  categories: string[];
  thread: Array<{
    id: string;
    sender_name: string;
    sender_email: string;
    subject: string;
    body_text: string;
    received_at: string;
  }>;
  analysis:
    | (EmailAnalysisSummary & {
        important_information: string[];
        confirmed_facts: string[];
        inferred_info: string[];
        ai_recommendations: string[];
      })
    | null;
}

export interface SuggestedReplyItem {
  id: string;
  email_id: string;
  recipients: string[];
  cc: string[];
  subject: string;
  body_text: string;
  original_ai_body: string;
  provider_draft_id?: string | null;
  status: string;
  sent_at?: string | null;
  original_email: {
    sender_name: string;
    sender_email: string;
    subject: string;
    body_text: string;
    received_at: string;
  };
  analysis: {
    primary_category: string;
    priority: PriorityLevel;
    main_purpose: string;
    suggested_action?: string | null;
  } | null;
}

export interface CommitmentItem {
  id: string;
  source_email_id?: string | null;
  title: string;
  description: string;
  responsible_person?: string | null;
  related_organization?: string | null;
  deadline?: string | null;
  priority: PriorityLevel;
  status: string;
  updated_at: string;
}

export interface MeetingItem {
  id: string;
  source_email_id?: string | null;
  title: string;
  organizer_email: string;
  attendees: string[];
  proposed_start?: string | null;
  proposed_end?: string | null;
  duration_minutes: number;
  timezone: string;
  has_conflict: boolean;
  conflicts: Array<{ summary: string; start: string; end: string }>;
  alternative_slots: Array<{ start: string; end: string; timezone: string }>;
  status: string;
  calendar_event?: {
    id: string;
    google_event_id: string;
    html_link?: string | null;
  } | null;
}

export interface DailyReport {
  generated_at: string;
  important_emails: Array<{
    id: string;
    sender: string;
    organization?: string | null;
    subject: string;
    priority: PriorityLevel;
    category: string;
    suggested_action?: string | null;
  }>;
  pending_replies: Array<{
    reply_id: string;
    email_id: string;
    to: string[];
    subject: string;
  }>;
  decisions_required: Array<{
    email_id: string;
    subject: string;
    organization?: string | null;
    required_action?: string | null;
    priority: PriorityLevel;
  }>;
  deadlines: Array<{
    id: string;
    title: string;
    responsible_person?: string | null;
    deadline?: string | null;
    priority: PriorityLevel;
    status: string;
  }>;
  meeting_requests: Array<{
    id: string;
    title: string;
    organizer_email: string;
    proposed_start?: string | null;
    has_conflict: boolean;
    status: string;
  }>;
  follow_ups: Array<{
    id: string;
    title: string;
    related_organization?: string | null;
    status: string;
  }>;
  suggested_ceo_actions: string[];
}

export interface AlertItem {
  id: string;
  email_id: string;
  priority: PriorityLevel;
  title: string;
  summary: string;
  channel: string;
  sent_at?: string | null;
}

export interface AuditLogItem {
  id: string;
  actor_type: string;
  event_type: string;
  entity_type: string;
  entity_id?: string | null;
  summary: string;
  created_at: string;
}

export interface CategoryMapping {
  id: string;
  name: string;
  category_label: string;
  category_color: string;
  description: string;
}

export interface IntegrationStatus {
  google: {
    mode: string;
    credentials_configured: boolean;
    connected_accounts: Array<{
      id: string;
      email: string;
      status: string;
      last_synced_at?: string | null;
    }>;
  };
  gmail: {
    mode: string;
    credentials_configured: boolean;
    pubsub_configured: boolean;
    scopes: string;
    connected_accounts: Array<{
      id: string;
      email: string;
      status: string;
      scopes?: string;
      last_synced_at?: string | null;
      history_id?: string | null;
    }>;
    watches: Array<{ id: string; provider_watch_id: string; expires_at: string; status: string }>;
  };
  ai: {
    provider: string;
    model: string;
  };
}
