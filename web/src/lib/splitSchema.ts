import { z } from "zod";

/**
 * The rules for the proposed auto-split before it is imported: every paper has a unique roll number, a page range inside the PDF
 * (AutoSplitItemIn: first_page >= 1, last_page >= 1; api/app/routes/imports.py) and ranges do not overlap. Messages are the wizard's own.
 */
const page = z.number({ error: "Enter a page number" });

export const splitItemSchema = z.object({
  student_external_id: z.string(),
  student_name: z.string(),
  first_page: page,
  last_page: page,
  confidence: z.number().nullish(),
  ta_ids: z.array(z.number()),
});

export type SplitItem = z.infer<typeof splitItemSchema>;
export interface SplitsForm {
  splits: SplitItem[];
}

export function splitsSchema(pageCount: number) {
  return z.object({ splits: z.array(splitItemSchema).min(1, "Add at least one paper") }).superRefine(({ splits }, ctx) => {
    // Checked in page order so a duplicate or overlap is reported on the later paper, whatever order the cards are in.
    const order = splits.map((s, i) => ({ s, i })).sort((a, b) => a.s.first_page - b.s.first_page || a.s.last_page - b.s.last_page);
    const seen = new Set<string>();
    let lastEnd = 0;
    for (const { s, i } of order) {
      const sid = s.student_external_id.trim();
      if (!sid)
        ctx.addIssue({
          code: "custom",
          path: ["splits", i, "student_external_id"],
          message: "Every paper needs a roll number / student ID.",
        });
      else if (seen.has(sid))
        ctx.addIssue({ code: "custom", path: ["splits", i, "student_external_id"], message: `Duplicate roll number: ${sid}` });
      seen.add(sid);
      if (s.first_page < 1 || s.last_page < s.first_page || s.last_page > pageCount) {
        ctx.addIssue({
          code: "custom",
          path: ["splits", i, "first_page"],
          message: `Invalid page range ${s.first_page}-${s.last_page} (1..${pageCount}).`,
        });
      } else if (s.first_page <= lastEnd) {
        ctx.addIssue({
          code: "custom",
          path: ["splits", i, "first_page"],
          message: `Page range ${s.first_page}-${s.last_page} overlaps another paper.`,
        });
      }
      lastEnd = Math.max(lastEnd, s.last_page);
    }
  });
}

/** Distinct problems, in order: the summary above the cards. Empty when the split can be imported. */
export function splitProblems(splits: unknown, pageCount: number): string[] {
  const r = splitsSchema(pageCount).safeParse({ splits });
  return r.success ? [] : [...new Set(r.error.issues.map((i) => i.message))];
}

/** The first message per field ("splits.0.first_page" → message), shown next to the inputs. */
export function splitFieldErrors(splits: unknown, pageCount: number): Record<string, string> {
  const r = splitsSchema(pageCount).safeParse({ splits });
  const out: Record<string, string> = {};
  if (!r.success) for (const i of r.error.issues) out[i.path.join(".")] ??= i.message;
  return out;
}
