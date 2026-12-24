import { expect, test, type APIRequestContext, type Page } from "@playwright/test";
import path from "node:path";
import { mkdirSync } from "node:fs";

export const ADMIN_STATE = "e2e/.auth/admin.json";
export const TA_STATE = "e2e/.auth/ta.json";

const REPO = path.resolve(import.meta.dirname, "../..");
export const SAMPLES = path.join(REPO, "samples");
export const ANSWER_PDFS = ["2024PH001", "2024PH002", "2024PH003", "2024PH004"].map((r) => path.join(SAMPLES, "answers", `${r}.pdf`));
export const STUDENTS = ["2024PH001", "2024PH002", "2024PH003", "2024PH004"];

export function env(name: string): string {
  const v = process.env[name];
  if (!v) throw new Error(`${name} is not set (see docs/development.md, "End-to-end tests")`);
  return v;
}

/** A name that never collides with an earlier run or another spec. */
export const uniqueName = (label: string) => `e2e ${label} ${Date.now().toString(36)}${Math.random().toString(36).slice(2, 5)}`;

/**
 * Headers the web middleware accepts for a state-changing call made outside the page (web/src/lib/csrf.ts): the request must be same-origin
 * (an Origin equal to the host it was sent to), or carry a JSON content type. Sending both is safe.
 */
function sameOriginHeaders(baseURL: string) {
  return { origin: new URL(baseURL).origin, "content-type": "application/json" };
}

export async function createExam(request: APIRequestContext, baseURL: string, name: string): Promise<number> {
  const res = await request.post("/api/exams", { data: { name }, headers: sameOriginHeaders(baseURL) });
  expect(res.status(), await res.text()).toBe(201);
  return (await res.json()).id;
}

/** Best-effort cleanup (admin): removes the exam and, with force, its papers and grades. Never fails a test. */
export async function deleteExam(request: APIRequestContext, baseURL: string, id: number | undefined) {
  if (id === undefined) return;
  await request.delete(`/api/exams/${id}?force=true`, { headers: sameOriginHeaders(baseURL) }).catch(() => undefined);
}

/**
 * Grading-dependent specs need the fake grader (deterministic half marks, no Claude calls): start the stack with GRADER_PROVIDER=fake.
 * Skips the test otherwise, unless E2E_GRADING=1 forces it (then a real provider is used and costs tokens, and the numbers differ).
 */
export async function requireFakeGrader(request: APIRequestContext) {
  if (process.env.E2E_GRADING === "1") return;
  const res = await request.get("/api/grader/status");
  const provider = res.ok() ? (await res.json()).provider : undefined;
  test.skip(provider !== "fake", `needs GRADER_PROVIDER=fake on the stack (it reports ${provider ?? "no provider"}); or set E2E_GRADING=1`);
}

/** Opens the exam page on a tab ("rubric", "import", "papers", ...). */
export async function openExamTab(page: Page, examId: number, tab: string) {
  await page.goto(`/admin/exams/${examId}#${tab}`);
}

/** Rubric tab: Import JSON (samples/rubric.json), then Save. */
export async function saveSampleRubric(page: Page, examId: number) {
  await openExamTab(page, examId, "rubric");
  await page.locator('input[type="file"]').setInputFiles(path.join(SAMPLES, "rubric.json"));
  await page.getByRole("button", { name: "Save rubric" }).click();
  await expect(page.getByText(/Saved as version 1/)).toBeVisible();
}

/**
 * Upload tab: "One PDF per student" (the default) with samples/answers/*.pdf and samples/files-mapping.csv, Preview, Import.
 * `assign` picks the "Assign to TAs" choice by its label ("Spread evenly across all TAs" gives every TA every paper).
 */
export async function importSamplePapers(page: Page, examId: number, assign?: string | RegExp) {
  await openExamTab(page, examId, "import");
  await page.locator("#pdfs").setInputFiles(ANSWER_PDFS);
  await page.locator("#csv").setInputFiles(path.join(SAMPLES, "files-mapping.csv"));
  if (assign) {
    await page.getByRole("button", { name: "Assign to TAs" }).click();
    await page.getByRole("option", { name: assign }).click();
    // "TAs per paper" appears for the spread choice; the server caps it at the number of TAs, so this gives every TA every paper.
    if (await page.locator("#rev").isVisible()) await page.locator("#rev").fill("99");
  }
  await page.getByRole("button", { name: "Preview" }).click();
  await expect(page.getByText(/Preview: 4 ready/)).toBeVisible();
  await page.getByRole("button", { name: "Import 4 papers" }).click();
  await expect(page.getByText("Imported 4 papers.")).toBeVisible();
}

/** Papers tab: "Grade all ungraded" and wait until every paper is ready for review. */
export async function gradeAllAndWait(page: Page, examId: number) {
  await openExamTab(page, examId, "papers");
  await page.getByRole("button", { name: "Grade all ungraded" }).click();
  await page.getByRole("dialog").getByRole("button", { name: "Grade all" }).click();
  // The list refreshes itself while papers are queued or grading; reload as a fallback so a missed refresh can't hang the wait.
  await expect
    .poll(
      async () => {
        await page.reload();
        return page.locator("tbody tr").filter({ has: page.locator(".badge", { hasText: /^review$/ }) }).count();
      },
      { timeout: 180_000, intervals: [2_000, 3_000, 5_000] },
    )
    .toBe(STUDENTS.length);
}

/** Opens the review screen of one student from the Papers tab. */
export async function openReview(page: Page, student: string) {
  await page.getByRole("link", { name: `Review ${student}` }).click();
  await expect(page.getByRole("heading", { name: /Question A\.1/ })).toBeVisible();
}

/** The gateway's sign-in form (Tinyauth): the page you land on when you open the app signed out. */
export const loginPassword = (page: Page) => page.locator('input[type="password"]').first();

/** Signs in through the Tinyauth login form and waits for the app's top bar. Saves the session to `statePath` when given. */
export async function signIn(page: Page, user: string, password: string, statePath?: string) {
  await page.goto("/");
  await page.locator('input[name="username"], input[type="text"], input[type="email"]').first().fill(user);
  await loginPassword(page).fill(password);
  await page.getByRole("button", { name: /log ?in|sign ?in|continue/i }).first().click();
  await page.getByRole("button", { name: "Log out" }).waitFor({ timeout: 30_000 });
  if (statePath) {
    mkdirSync(path.dirname(statePath), { recursive: true });
    await page.context().storageState({ path: statePath });
  }
}
