import { useEffect, useState } from "react";
import { api } from "../lib/api";
import type { User } from "../lib/types";

export default function Account({ ldapAdminUrl = "" }: { ldapAdminUrl?: string }) {
  const [me, setMe] = useState<User | null>(null);

  useEffect(() => {
    let alive = true;
    api<User>("/auth/me").then((u) => { if (alive) setMe(u); }).catch(() => {});
    return () => { alive = false; };
  }, []);

  return (
    <div className="stack" style={{ maxWidth: 480 }}>
      <h1>Account</h1>
      {me && <p className="muted">{me.name ? `${me.name} · ` : ""}{me.email} · {me.role === "admin" ? "Admin" : "TA"}</p>}
      <div className="card stack">
        <p style={{ margin: 0 }}>
          Your sign-in, name and role are managed in the user directory (LDAP), not here. Change your password or name
          there{ldapAdminUrl ? <> at <a href={ldapAdminUrl}>{ldapAdminUrl.replace(/^https?:\/\//, "")}</a></> : ""}, and ask an administrator to change your role.
        </p>
      </div>
    </div>
  );
}
