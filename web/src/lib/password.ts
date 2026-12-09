/** Checks for the Account page's password form. The server has the last word: the directory may add rules of its own. */

export const MIN_PASSWORD = 8; // the API's own minimum (LLDAP's is the same)

/** Why this change can't be sent yet, or "" when it can. */
export function passwordProblem(current: string, next: string, again: string): string {
  if (!current) return "Enter your current password";
  if (next.length < MIN_PASSWORD) return `The new password needs at least ${MIN_PASSWORD} characters`;
  if (next === current) return "The new password must differ from the current one";
  if (again !== next) return "The two new passwords don't match";
  return "";
}
