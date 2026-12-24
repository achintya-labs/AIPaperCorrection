import { expect, test } from "@playwright/test";
import { ADMIN_STATE, deleteExam, gradeAllAndWait, importSamplePapers, openReview, requireFakeGrader, saveSampleRubric, uniqueName } from "./helpers";

test.use({ storageState: ADMIN_STATE });

test("create exam, rubric, import, grade, review", async ({ page, baseURL }) => {
  test.setTimeout(300_000);
  await requireFakeGrader(page.request);
  let examId: number | undefined;
  try {
    // Create the exam through the Exams page, as a person would.
    const name = uniqueName("import-review");
    await page.goto("/admin/exams");
    await page.getByLabel("New exam").fill(name);
    await page.getByRole("button", { name: "Create" }).click();
    await page.waitForURL(/\/admin\/exams\/(\d+)/);
    examId = Number(new URL(page.url()).pathname.split("/").pop());
    await expect(page.getByRole("heading", { name })).toBeVisible();

    await saveSampleRubric(page, examId);
    await importSamplePapers(page, examId);
    await gradeAllAndWait(page, examId);

    await openReview(page, "2024PH001");

    // Approve Claude's grade for question A.1 (the fake grader gives half marks).
    const a1 = page.locator("article.grade", { hasText: "Question A.1" });
    await a1.getByRole("button", { name: "Approve AI grade" }).click();
    await expect(a1.getByText("Approved")).toBeVisible();

    // Edit the score and feedback of question A.2, then save.
    const a2 = page.locator("article.grade", { hasText: "Question A.2" });
    await a2.getByLabel(/^Score/).fill("2");
    await a2.getByLabel("Feedback").fill("Checked by a human.");
    await a2.getByRole("button", { name: "Save changes" }).click();
    await expect(a2.getByText("Saved your changes")).toBeVisible();

    // The edit survives a reload (it is stored as the TA's final_* values, Claude's own output stays as it was).
    await page.reload();
    const a2again = page.locator("article.grade", { hasText: "Question A.2" });
    await expect(a2again.getByLabel(/^Score/)).toHaveValue("2");
    await expect(a2again.getByLabel("Feedback")).toHaveValue("Checked by a human.");
    await expect(a2again.getByText("Fake grader: half marks.")).toBeVisible();
  } finally {
    await deleteExam(page.request, baseURL!, examId);
  }
});
