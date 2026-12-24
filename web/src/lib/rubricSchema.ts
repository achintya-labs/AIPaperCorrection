import { z } from "zod";

/**
 * The rubric form's rules, mirroring the API (api/app/routes/exams.py): at least one question (RubricIn.questions min_length=1),
 * max_points > 0 (QuestionIn), no duplicate question numbers and positive criteria points not above max_points (_validate_rubric).
 * Messages are the ones the editor has always shown, so the server's 422 would say the same in spirit.
 */
const num = z.number({ error: "Enter a number" });

export const criterionSchema = z.object({ description: z.string(), points: num });

export const questionSchema = z.object({
  number: z.string(),
  text: z.string(),
  max_points: num,
  expected_answer: z.string(),
  criteria: z.array(criterionSchema),
});

const round2 = (n: number) => String(Math.round(n * 100) / 100);

export const rubricSchema = z
  .object({ questions: z.array(questionSchema).min(1, "Add at least one question") })
  .superRefine(({ questions }, ctx) => {
    const seen = new Set<string>();
    questions.forEach((q, i) => {
      const n = q.number.trim();
      if (!n) ctx.addIssue({ code: "custom", path: ["questions", i, "number"], message: "Every question needs a number" });
      else if (seen.has(n))
        ctx.addIssue({ code: "custom", path: ["questions", i, "number"], message: `Question number ${n} is used twice` });
      seen.add(n);
      if (!(q.max_points > 0)) {
        ctx.addIssue({ code: "custom", path: ["questions", i, "max_points"], message: `Question ${n || "?"}: max points must be above 0` });
      }
      // Only positive criteria count towards the cap; a negative one is a deduction.
      const sum = q.criteria.reduce((s, c) => s + Math.max(0, c.points), 0);
      if (sum > q.max_points) {
        ctx.addIssue({
          code: "custom",
          path: ["questions", i, "max_points"],
          message: `Question ${n || "?"}: criteria add up to ${round2(sum)}, above max ${round2(q.max_points)}`,
        });
      }
    });
  });

export type RubricForm = z.infer<typeof rubricSchema>;
export type QuestionForm = z.infer<typeof questionSchema>;

/** Every distinct problem, in order: the editor's warning list. */
export function rubricProblems(questions: unknown): string[] {
  const r = rubricSchema.safeParse({ questions });
  return r.success ? [] : [...new Set(r.error.issues.map((i) => i.message))];
}

/** The first message per field ("questions.0.max_points" → message), for showing errors next to the inputs. */
export function fieldErrors(questions: unknown): Record<string, string> {
  const r = rubricSchema.safeParse({ questions });
  const out: Record<string, string> = {};
  if (!r.success) for (const i of r.error.issues) out[i.path.join(".")] ??= i.message;
  return out;
}
