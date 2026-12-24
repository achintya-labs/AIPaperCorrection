import { useEffect, useState } from "react";
import { client, unwrap, errMsg } from "../lib/api";
import { MIN_PASSWORD, passwordProblem } from "../lib/password";
import type { Me } from "../lib/types";
import { Alert } from "./ui";

function ChangePassword() {
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [again, setAgain] = useState("");
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState<{ tone: "ok" | "bad"; text: string } | null>(null);

  const problem = passwordProblem(current, next, again);
  // Only say what is wrong once they have started on the new password, not on an empty form.
  const showProblem = problem !== "" && (next !== "" || again !== "");

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    if (problem || busy) return;
    setBusy(true);
    setNote(null);
    try {
      await client.POST("/auth/password", { body: { current_password: current, new_password: next } });
      setCurrent(""); setNext(""); setAgain("");
      setNote({ tone: "ok", text: "Your password was changed. Use it the next time you sign in." });
    } catch (err) {
      setNote({ tone: "bad", text: errMsg(err) });
      setCurrent("");
    } finally {
      setBusy(false);
    }
  }

  return (
    <form className="card account-form" onSubmit={submit} autoComplete="on">
      <div className="account-form-head">
        <h2>Change password</h2>
        <p className="small muted">At least {MIN_PASSWORD} characters.</p>
      </div>
      <div className="account-fields">
        <div className="field">
          <label htmlFor="pw-current">Current password</label>
          <input id="pw-current" type="password" autoComplete="current-password" value={current} disabled={busy}
            onChange={(e) => setCurrent(e.target.value)} />
        </div>
        <div className="account-new-group">
          <div className="field">
            <label htmlFor="pw-new">New password</label>
            <input id="pw-new" type="password" autoComplete="new-password" value={next} disabled={busy} minLength={MIN_PASSWORD}
              onChange={(e) => setNext(e.target.value)} />
          </div>
          <div className="field">
            <label htmlFor="pw-again">New password again</label>
            <input id="pw-again" type="password" autoComplete="new-password" value={again} disabled={busy}
              aria-invalid={showProblem && again !== next} onChange={(e) => setAgain(e.target.value)} />
          </div>
        </div>
      </div>
      {showProblem && <p className="field-error" role="status">{problem}</p>}
      {note && <Alert tone={note.tone}>{note.text}</Alert>}
      <div className="actionbar">
        <button type="submit" className="primary" disabled={busy || problem !== ""}>{busy ? "Changing…" : "Change password"}</button>
      </div>
    </form>
  );
}

export default function Account({ ldapAdminUrl = "" }: { ldapAdminUrl?: string }) {
  const [me, setMe] = useState<Me | null>(null);

  useEffect(() => {
    let alive = true;
    unwrap(client.GET("/auth/me")).then((u) => { if (alive) setMe(u); }).catch(() => {});
    return () => { alive = false; };
  }, []);

  return (
    <div className="stack account-page">
      <div className="account-head">
        <h1>Account</h1>
        {me && <p className="muted small">{me.name ? `${me.name} · ` : ""}{me.email} · {me.role === "admin" ? "Admin" : "TA"}</p>}
      </div>
      {me?.password_change && <ChangePassword />}
      <div className="card stack">
        <p style={{ margin: 0 }}>
          Your sign-in, name and role are managed in the user directory (LDAP), not here.
          {me && !me.password_change && " Password changes are turned off on this server: ask an administrator to reset yours."}
          {" "}Ask an administrator to change your name or role
          {ldapAdminUrl ? <>; administrators manage people at <a href={ldapAdminUrl}>{ldapAdminUrl.replace(/^https?:\/\//, "")}</a></> : ""}.
        </p>
      </div>
    </div>
  );
}
