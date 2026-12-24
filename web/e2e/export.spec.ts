import { expect, test } from "@playwright/test";
import { ADMIN_STATE, STUDENTS, createExam, deleteExam, gradeAllAndWait, importSamplePapers, openExamTab, openReview, requireFakeGrader, saveSampleRubric, uniqueName } from "./helpers";

test.use({ storageState: ADMIN_STATE });

test("grades TSV: header, one line per paper, no tabs or line breaks inside cells, formulas neutralised", async ({ page, baseURL }) => {
  test.setTimeout(300_000);
  await requireFakeGrader(page.request);
  let examId: number | undefined;
  try {
    examId = await createExam(page.request, baseURL!, uniqueName("export"));
    await saveSampleRubric(page, examId);
    await importSamplePapers(page, examId);
    await gradeAllAndWait(page, examId);

    // Put a formula-looking, multi-line feedback into one grade: the export must prefix it with ' and flatten the line break.
    await openReview(page, "2024PH001");
    const a1 = page.locator("article.grade", { hasText: "Question A.1" });
    await a1.getByLabel("Feedback").fill("=1+1\nsecond line");
    await a1.getByRole("button", { name: "Save changes" }).click();
    await expect(a1.getByText("Saved your changes")).toBeVisible();

    // Download through the UI, the way an admin does.
    await openExamTab(page, examId, "papers");
    await page.getByRole("button", { name: "Export" }).click();
    const [download] = await Promise.all([page.waitForEvent("download"), page.getByRole("menuitem", { name: "Export grades (TSV)" }).click()]);
    expect(download.suggestedFilename()).toMatch(/\.tsv$/);
    const path = await download.path();
    const text = (await import("node:fs")).readFileSync(path, "utf8");

    const lines = text.replace(/\n$/, "").split("\n");
    expect(lines).toHaveLength(1 + STUDENTS.length); // header + one row per paper: a cell with a line break would add rows
    const header = lines[0].split("\t");
    expect(header.slice(0, 2)).toEqual(["student_id", "name"]);
    expect(header).toEqual(expect.arrayContaining(["QA.1", "total", "status", "ta_names", "ta_emails", "QA.1 feedback"]));
    for (const line of lines.slice(1)) expect(line.split("\t")).toHaveLength(header.length); // no stray tabs inside cells
    expect(text).not.toContain("\r");

    const row = lines.find((l) => l.startsWith("2024PH001\t"))!;
    const feedbackCol = header.indexOf("QA.1 feedback");
    expect(row.split("\t")[feedbackCol]).toBe("'=1+1 | second line");
  } finally {
    await deleteExam(page.request, baseURL!, examId);
  }
});
