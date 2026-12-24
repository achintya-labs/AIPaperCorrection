import type { components } from "./schema";

// Re-exported from the generated schema (src/lib/schema.d.ts, `npm run gen:api`).
export type Schemas = components["schemas"];
type S = Schemas;
export type Role = S["Role"];
export type SubmissionStatus = S["SubmissionStatus"];
export type GradeStatus = S["GradeStatus"];
export type SplitJobStatus = S["SplitJobStatus"];
export type MoodleRowState = S["State"];

export type User = S["UserOut"];
/** What /auth/me answers: the user, and whether this server lets people change their own password. */
export type Me = S["MeOut"];
export type UserAdmin = S["UserAdminOut"];
export type Exam = S["ExamOut"];
export type Criterion = S["Criterion"];
export type RubricVersion = S["RubricVersionOut"];
export type OverviewSeries = S["Series"];
export type OverviewBin = S["Bin"];
export type ExamOverview = S["Overview"];
export type Student = S["StudentOut"];
export type Submission = S["SubmissionOut"];
export type Page = S["PageOut"];
export type ImportItem = S["ImportItem"];
export type ImportResult = S["ImportResult"];
export type ProposedSplit = S["ProposedSplit"];
export type AutoSplitResult = S["AutoSplitResult"];
export type MoodlePreviewRow = S["RowOut"];
export type MoodleWorksheetOnly = S["WorksheetPerson"];
export type MoodleExamOnly = S["ExamPerson"];
export type MoodlePreview = S["Preview"];
export type MoodleChunkPart = S["Part"];
export type MoodleTooLarge = S["TooLarge"];
export type MoodleChunks = S["Chunks"];

// Hand-written: client-only shapes, or the backend schema is too loose to type the UI against.

/** The rubric editor's question: `id` is absent until the question is saved. */
export interface Question {
  id?: number;
  number: string;
  text: string;
  max_points: number;
  expected_answer: string;
  criteria: Criterion[];
}
export interface Rubric {
  id: number;
  exam_id: number;
  version: number;
  questions: Question[];
}

// The schema types `criteria` as unknown[], `regrade_status` as string.
export interface Grade {
  id: number;
  question_id: number;
  question_number: string;
  question_text: string;
  expected_answer: string;
  criteria: Criterion[];
  max_points: number;
  ai_score: number | null;
  ai_feedback: string;
  ai_note: string;
  ai_confidence: number | null;
  final_score: number | null;
  final_feedback: string | null;
  status: GradeStatus;
  version: number;
  reviewed_by: number | null;
  /** The rubric version this question was evaluated on. */
  rubric_version: number;
  /** A queued / processing / failed single-question re-evaluation, and the version it uses. */
  regrade_status: "queued" | "processing" | "failed" | null;
  regrade_error: string | null;
  regrade_rubric_version: number | null;
}
export interface SubmissionDetail extends Omit<S["SubmissionDetail"], "grades"> {
  grades: Grade[];
}

// The schema types `source` as string.
export interface UsageWindow {
  key: string;
  label: string;
  used_percent: number | null; // 0-100
  resets_at: string | null; // ISO-8601
  status: string | null; // allowed | allowed_warning | rejected
  detail: string | null;
}
export interface Usage {
  source: "subscription" | "api_key";
  model: string;
  checked_at: string;
  windows: UsageWindow[];
}
