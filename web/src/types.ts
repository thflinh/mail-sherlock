export interface Account {
  email: string;
  status: "active" | "cached" | "syncing" | "needs_login" | "failed";
  emailCount: number;
  lastSynced: number | null; // Unix timestamp
}

export interface AccountsResponse {
  active: string | null;
  accounts: Account[];
}

export interface Tag {
  label: string;
  bg: string;
  color: string;
}

export interface EmailResult {
  id: string;
  from: string;
  subject: string;
  snippet: string;
  date?: string;
  score?: number;
  account?: string;
  smartLabels?: string[];
  isUnread?: boolean;
  hasAttachment?: boolean;
  /* enriched client-side */
  initials?: string;
  avatarBg?: string;
  avatarColor?: string;
  tags?: Tag[];
}

export type AgentMode = "find" | "answer" | "summarize" | "extract" | "chitchat" | "clarify";

/** An email a reply uses, and its sentence closest to what the reply says ("" if none is). Emails are numbered in the order used. */
export interface Citation {
  n: number;
  id: string;
  quote: string;
}

export interface SearchResponse {
  reply?: string;
  mode?: AgentMode;
  results: EmailResult[];
  gmailAuthEmail?: string | null;
  accounts?: string[];
  intent?: Record<string, unknown>;
  clarification?: string | null;
}

/** A paragraph, heading or list item of an email. `quote`: it belongs to an earlier message. */
export interface EmailBlock {
  kind: "heading" | "text" | "item";
  number?: string;
  parts: { text: string; href: string | null; bold: boolean }[];
  quote: boolean;
}

export interface EmailDetail {
  id: string;
  subject: string;
  sender: string;
  date: string;
  attachments: string[]; // file names
  blocks: EmailBlock[];
}
