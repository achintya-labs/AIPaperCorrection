import { expect, test } from "@playwright/test";
import { ADMIN_STATE, createExam, deleteExam, gradeAllAndWait, importSamplePapers, openReview, requireFakeGrader, saveSampleRubric, uniqueName } from "./helpers";

test.use({ storageState: ADMIN_STATE });

// Grades use optimistic locking: a stale save gets 409 with the current grade, and the screen keeps the writer's draft.
test("a stale save shows the other person's values and keeps the draft", async ({ browser, page, baseURL }) => {
  test.setTimeout(300_000);
  await requireFakeGrader(page.request);
  let examId: number | undefined;
  try {
    examId = await createExam(page.request, baseURL!, uniqueName("conflict"));
    await saveSampleRubric(page, examId);
    await importSamplePapers(page, examId);
    await gradeAllAndWait(page, examId);

    // Two people (the same admin account in two browser contexts) open the same paper.
    const other = await browser.newContext({ storageState: ADMIN_STATE, ignoreHTTPSErrors: true, baseURL });
    const pageB = await other.newPage();
    try {
      await openReview(page, "2024PH001");
      await pageB.goto("/admin/exams/" + examId + "#papers");
      await openReview(pageB, "2024PH001");

      const gradeOf = (p: typeof page) => p.locator("article.grade", { hasText: "Question A.1" });

      // A saves first.
      const a = gradeOf(page);
      await a.getByLabel(/^Score/).fill("2");
      await a.getByLabel("Feedback").fill("First reviewer's feedback");
      await a.getByRole("button", { name: "Save changes" }).click();
      await expect(a.getByText("Saved your changes")).toBeVisible();

      // B still holds the old version and saves a different draft.
      const b = gradeOf(pageB);
      await b.getByLabel(/^Score/).fill("1.5");
      await b.getByLabel("Feedback").fill("Second reviewer's draft");
      await b.getByRole("button", { name: "Save changes" }).click();

      await expect(b.getByText(/Someone else changed this grade first/)).toBeVisible();
      await expect(b.getByText(/now 2 pts/)).toBeVisible();
      await expect(b.getByText(/First reviewer's feedback/)).toBeVisible();
      // B's draft is kept in the inputs.
      await expect(b.getByLabel(/^Score/)).toHaveValue("1.5");
      await expect(b.getByLabel("Feedback")).toHaveValue("Second reviewer's draft");
    } finally {
      await other.close();
    }
  } finally {
    await deleteExam(page.request, baseURL!, examId);
  }
});
