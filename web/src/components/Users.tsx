import { useEffect, useState } from "react";
import { api, errMsg } from "../lib/api";
import type { UserAdmin } from "../lib/types";
import { Alert } from "./ui";
import { matchesQuery } from "../lib/search";
import SearchBox, { NoMatches } from "./SearchBox";

const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? "" : "s"}`;

export default function Users({ ldapAdminUrl = "" }: { ldapAdminUrl?: string }) {
  const [users, setUsers] = useState<UserAdmin[] | null>(null);
  const [error, setError] = useState("");
  const [q, setQ] = useState("");

  useEffect(() => {
    let alive = true;
    api<UserAdmin[]>("/auth/users").then((u) => { if (alive) setUsers(u); }).catch((e) => { if (alive) setError(errMsg(e)); });
    return () => { alive = false; };
  }, []);

  return <Directory users={users} error={error} ldapAdminUrl={ldapAdminUrl} q={q} setQ={setQ} />;
}

/** Accounts, names and roles live in LDAP, so this is a read-only view of who is enrolled and as what. */
function Directory({ users, error, ldapAdminUrl, q, setQ }: {
  users: UserAdmin[] | null; error: string; ldapAdminUrl: string; q: string; setQ: (v: string) => void;
}) {
  const visible = (users ?? []).filter((u) =>
    matchesQuery([u.email, u.name, u.role === "admin" ? "admin" : "ta", u.active ? "enrolled" : "not enrolled"], q),
  );
  return (
    <div className="stack">
      <h2 style={{ margin: 0 }}>Users</h2>
      {error && <Alert tone="bad">{error}</Alert>}
      <div className="card row between">
        <span className="muted">
          People and roles come from the user directory (LDAP). Add someone to the admin or TA group there to give them access.
        </span>
        {ldapAdminUrl && <a className="btn primary" href={ldapAdminUrl}>Manage in LLDAP</a>}
      </div>
      {users && users.length > 0 && (
        <SearchBox value={q} onChange={setQ} label="Search users" placeholder="Search email, name, role, status"
          shown={visible.length} total={users.length} />
      )}
      <div className="card table-card">
        {!users ? <p className="muted" style={{ padding: "1rem" }}>Loading…</p> : visible.length === 0 ? (
          <NoMatches query={q} onClear={() => setQ("")} />
        ) : (
          <table>
            <thead><tr><th>User</th><th>Role</th><th>Status</th><th>Activity</th></tr></thead>
            <tbody>
              {visible.map((u) => (
                <tr key={u.id}>
                  <td><strong>{u.email}</strong>{u.name && <div className="muted small">{u.name}</div>}</td>
                  <td><span className={`badge ${u.role === "admin" ? "" : "neutral"}`}>{u.role === "admin" ? "Admin" : "TA"}</span></td>
                  <td><span className={`badge ${u.active ? "ok" : "bad"}`}>{u.active ? "enrolled" : "not enrolled"}</span></td>
                  <td className="small muted">{plural(u.assigned_papers, "paper")} assigned · {plural(u.reviewed_grades, "grade")} reviewed</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
    </div>
  );
}
