/** What the backend sends (backend/app/). */
import type { Region } from "./geometry";

export type Me = {
  id: string;
  email: string;
  is_admin: boolean;
  max_upload_mb: number;
  questions_per_day: number;
  questions_left: number;
};

export type Space = {
  id: string;
  name: string;
  kind: "personal" | "group";
  role: "owner" | "member";
};

export type Member = {
  user_id: string;
  email: string;
  role: "owner" | "member";
  joined_at: string;
};

export type Invitation = {
  id: string;
  created_at: string;
  expires_at: string;
  uses: number;
  max_uses: number;
  state: "open" | "used_up" | "expired" | "stopped";
  for_new_accounts: boolean;
};

export type DocumentStatus = "queued" | "processing" | "done" | "failed";

export type Doc = {
  id: string;
  filename: string;
  kind: "pdf" | "pptx" | "png" | "jpeg";
  size_bytes: number;
  created_at: string;
  status: DocumentStatus;
  failure: string | null;
  finished_at: string | null;
  pages: number;
  pages_with_problems: number;
  can_delete: boolean;
};

export type Page = {
  page: number;
  width: number;
  height: number;
  status: "ok" | "empty" | "failed";
  ocr: boolean;
  problems: string[];
};

export type DocDetails = Doc & { page_list: Page[] };

export type Citation = {
  chunk_id: string;
  document_id: string;
  filename: string;
  page: number;
  regions: Region[];
  kind: "text" | "table" | "figure";
  heading: string | null;
  text: string;
  ai_description: string | null;
};

export type Answer = {
  answer_id: string;
  answered: boolean;
  answer: string;
  citations: Citation[];
  which_document: boolean;
  whole_document: {
    document_id: string;
    filename: string;
    passages_read: number;
    passages: number;
  } | null;
  ai_description_cited: boolean;
  questions_left: number;
};

export type Reason = "wrong" | "incomplete" | "bad_source" | "missed" | "other";

export type Feedback = {
  useful: boolean;
  reason: Reason | null;
  share_question: boolean;
  question: string | null;
};

export const isBusy = (doc: Doc) => doc.status === "queued" || doc.status === "processing";
