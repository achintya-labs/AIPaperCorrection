import { expect, test } from "@playwright/test";
import { ADMIN_STATE, STUDENTS, TA_STATE, createExam, deleteExam, gradeAllAndWait, importSamplePapers, requireFakeGrader, saveSampleRubric, uniqueName } from "./helpers";

// What a TA may do: web/src/lib/access.ts, api/app/permissions.py. A TA sees only the exams they are assigned papers in, reads Papers,
// Rubric and Overview, cannot open the Upload / Advanced tabs or the admin pages, and can review the papers assigned to them.

test.describe("admin sets up an exam assigned to every TA", () => {
  test.use({ storageState: ADMIN_STATE });
  test.describe.configure({ mode: "serial" });

  let examId: number | undefined;
  let examName = "";

  test("setup", async ({ page, baseURL }) => {
    test.setTimeout(300_000);
    await requireFakeGrader(page.request);
    examName = uniqueName("ta");
    examId = await createExam(page.request, baseURL!, examName);
    await saveSampleRubric(page, examId);
    await importSamplePapers(page, examId, "Spread evenly across all TAs");
    await gradeAllAndWait(page, examId);
    // Hand over to the TA specs below (same worker process, serial mode).
    process.env.E2E_TA_EXAM_ID = String(examId);
    process.env.E2E_TA_EXAM_NAME = examName;
  });

  test.describe("the TA", () => {
    test.use({ storageState: TA_STATE });

    test("sees the assigned papers in their queue and can open one", async ({ page }) => {
      test.skip(!process.env.E2E_TA_EXAM_ID, "setup did not run (needs the fake grader)");
      await page.goto("/");
      for (const s of STUDENTS) await expect(page.getByRole("cell", { name: s }).first()).toBeVisible();
      await expect(page.getByRole("cell", { name: process.env.E2E_TA_EXAM_NAME! }).first()).toBeVisible();
      await page.getByRole("row", { name: new RegExp(STUDENTS[0]) }).first().click();
      await expect(page.getByRole("heading", { name: /Question A\.1/ })).toBeVisible();
    });

    test("cannot use the admin pages or the admin-only tabs", async ({ page }) => {
      test.skip(!process.env.E2E_TA_EXAM_ID, "setup did not run (needs the fake grader)");
      // The Admin (people) section is redirected away by the middleware.
      await page.goto("/admin/users");
      await expect(page).not.toHaveURL(/\/admin\/users/);
      // The exam page offers read-only tabs only.
      await page.goto(`/admin/exams/${process.env.E2E_TA_EXAM_ID}`);
      await expect(page.getByRole("tab", { name: "Papers" })).toBeVisible();
      await expect(page.getByRole("tab", { name: "Rubric" })).toBeVisible();
      await expect(page.getByRole("tab", { name: "Overview" })).toBeVisible();
      await expect(page.getByRole("tab", { name: "Upload" })).toHaveCount(0);
      await expect(page.getByRole("tab", { name: "Advanced" })).toHaveCount(0);
      await expect(page.getByRole("button", { name: "Grade all ungraded" })).toHaveCount(0);
      // And the API refuses what the UI hides.
      const origin = new URL(page.url()).origin;
      const tsv = await page.request.get(`/api/exams/${process.env.E2E_TA_EXAM_ID}/export.tsv`);
      expect(tsv.status()).toBe(403);
      const del = await page.request.delete(`/api/exams/${process.env.E2E_TA_EXAM_ID}?force=true`, { headers: { origin, "content-type": "application/json" } });
      expect(del.status()).toBe(403);
    });

    test("cannot create exams", async ({ page }) => {
      await page.goto("/admin/exams");
      await expect(page.getByRole("heading", { name: "Exams" })).toBeVisible();
      await expect(page.getByLabel("New exam")).toHaveCount(0);
    });
  });

  test("cleanup", async ({ page, baseURL }) => {
    await deleteExam(page.request, baseURL!, examId);
  });
});
