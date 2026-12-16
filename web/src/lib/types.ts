export type Role = "admin" | "ta";
export type SubmissionStatus =
  | "uploaded" | "queued" | "grading" | "ready_for_review" | "reviewed" | "failed";
export type GradeStatus = "pending" | "reviewed" | "overridden";

export interface User { id: number; email: string; name: string; role: Role; permissions: string[] }
/** What /auth/me answers: the user, and whether this server lets people change their own password. */
export interface Me extends User { password_change: boolean }
export interface UserAdmin extends User { active: boolean; assigned_papers: number; reviewed_grades: number }
export interface Exam { id: number; name: string; model_override: string | null; ta_locked?: boolean }
export interface Criterion { description: string; points: number }
export interface Question {
  id?: number;
  number: string;
  text: string;
  max_points: number;
  expected_answer: string;
  criteria: Criterion[];
}
export interface Rubric { id: number; exam_id: number; version: number; questions: Question[] }
export interface RubricVersion { version: number; created_at: string; questions: number; total_points: number; papers: number }
export interface OverviewSeries { count: number; mean: number | null; std_dev: number | null }
export interface OverviewBin { start: number; end: number; graded: number; reviewed: number }
export interface ExamOverview {
  exam_id: number;
  exam_name: string;
  total_papers: number;
  max_score: number | null;
  graded: OverviewSeries;
  reviewed: OverviewSeries;
  bin_width: number;
  auto_bin_width: number;
  bins: OverviewBin[];
}
export interface Student { id: number; external_id: string; name: string }

export interface Submission {
  id: number;
  exam_id: number;
  student: Student;
  ta_ids: number[];
  status: SubmissionStatus;
  overall_confidence: number | null;
  grades_total: number;
  grades_reviewed: number;
  min_confidence: number | null;
  score_total: number | null;
  max_score: number | null;
  /** Rubric versions the paper's grades were evaluated on (several after single-question re-evaluations). */
  rubric_versions: number[];
  /** Questions currently queued or being re-evaluated. */
  regrading: number;
}
export interface Page {
  index: number;
  question_numbers: string[];
  transcription: string;
  confidence: number | null;
}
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
export interface SubmissionDetail extends Submission { locked?: boolean; error: string | null; pages: Page[]; grades: Grade[] }

export interface ImportItem {
  student_external_id: string;
  filename: string;
  pages: number | null;
  status: "ok" | "conflict" | "error";
  detail: string;
  ta_emails: string[];
  submission_id: number | null;
}
export interface ImportResult { dry_run: boolean; created: number; items: ImportItem[] }

export interface ProposedSplit {
  student_external_id: string;
  student_name: string;
  first_page: number;
  last_page: number;
  confidence: number | null;
}
export type SplitJobStatus = "queued" | "processing" | "ready" | "failed";
export interface AutoSplitResult {
  split_token: string;
  filename: string;
  page_count: number;
  status: SplitJobStatus;
  error: string | null;
  allowed_roll_numbers: string[];
  roll_names: Record<string, string>;
  splits: ProposedSplit[];
  existing_student_ids: string[];
}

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

export type MoodleRowState = "new" | "unchanged" | "override" | "kept" | "skipped";
export interface MoodlePreviewRow {
  identifier: string;
  name: string;
  student_id: string;
  state: MoodleRowState;
  reason: string | null;
  current_grade: number | null;
  new_grade: number | null;
  reviewed: boolean;
}
export interface MoodleWorksheetOnly { identifier: string; name: string; student_id: string }
export interface MoodleExamOnly { submission_id: number; student_id: string; name: string }
export interface MoodlePreview {
  columns: string[];
  match_column: string | null;
  max_grade: { worksheet: number | null; exam: number | null };
  rows: MoodlePreviewRow[];
  only_in_worksheet: MoodleWorksheetOnly[];
  only_in_exam: MoodleExamOnly[];
  warnings: string[];
}
export interface MoodleChunkPart { part: number; filename: string; size_bytes: number; count: number }
export interface MoodleTooLarge { identifier: string; name: string; size_bytes: number }
export interface MoodleChunks { plan: string; parts: MoodleChunkPart[]; too_large: MoodleTooLarge[] }
