import { defineMiddleware } from "astro:middleware";
import { csrfBlocked, firstValue, parseAllowedHosts } from "./lib/csrf";
import { pageAllowed } from "./lib/access";

const API = process.env.API_INTERNAL_URL ?? "http://localhost:8000";

interface Who { user: App.Locals["user"]; status: number }

async function currentUser(h: Headers): Promise<Who> {
  const headers: Record<string, string> = {};
  // You are identified by your Tinyauth session cookie: the API checks it with Tinyauth (no identity headers are trusted).
  const cookie = h.get("cookie");
  if (cookie) headers.cookie = cookie;
  else return { user: null, status: 401 };
  // The API picks the Tinyauth of the domain the person used (each extra domain has its own cookie), and this fetch goes to api:8000,
  // so the address the browser used has to be passed on, the way Caddy passes it to us.
  const host = firstValue(h.get("x-forwarded-host")) ?? h.get("host");
  if (host) headers["x-forwarded-host"] = host;
  try {
    const res = await fetch(`${API}/auth/me`, { headers });
    return { user: res.ok ? await res.json() : null, status: res.status };
  } catch {
    return { user: null, status: 503 };
  }
}

const NOTICE: Record<number, [string, string]> = {
  401: ["Not signed in", "This page is only reachable through the sign-in gateway. Open it from its normal address."],
  403: ["Not enrolled in Paper Grader", "You are signed in, but your account is not in the Paper Grader admin or TA group. Ask an administrator to add you."],
  503: ["Temporarily unavailable", "The service or the user directory can't be reached right now. Try again in a minute."],
};

/** A plain page for sign-in problems (the login screen belongs to the gateway, so there is no login page here). */
function notice(status: number): Response {
  const [title, text] = NOTICE[status] ?? NOTICE[503];
  // Signed in but not allowed in: offer a real sign-out (so someone else can sign in), which ends the session and returns to the login screen.
  const logout = status === 403
    ? `<p><button id="out" style="font:inherit;padding:.4rem .8rem">Sign out</button></p>` +
      `<script>document.getElementById("out").onclick=async()=>{try{await fetch("/api/auth/logout",{method:"POST",headers:{"content-type":"application/json"}})}finally{location.href="/"}}</script>`
    : "";
  const html = `<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>${title}</title>` +
    `<body style="background:#0a0a0a;color:#ededed;font:16px system-ui,sans-serif;display:grid;place-items:center;min-height:100vh;margin:0">` +
    `<main style="max-width:28rem;padding:1.5rem"><h1 style="font-size:1.4rem">${title}</h1><p style="color:#8f8f8f">${text}</p>${logout}</main>`;
  return new Response(html, { status, headers: { "content-type": "text/html; charset=utf-8" } });
}

export const onRequest = defineMiddleware(async (ctx, next) => {
  // Cross-site request protection for every route, including the /api proxy. Configured at runtime
  // (ALLOWED_HOSTS) so a single published image works on any hostname; see lib/csrf.ts.
  const h = ctx.request.headers;
  if (csrfBlocked({
    method: ctx.request.method,
    origin: h.get("origin"),
    host: firstValue(h.get("x-forwarded-host")) ?? h.get("host"),
    contentType: h.get("content-type"),
    allowedHosts: parseAllowedHosts(process.env.ALLOWED_HOSTS),
  })) {
    return new Response("Cross-site POST form submissions are forbidden", { status: 403 });
  }

  const path = ctx.url.pathname;
  // The proxy forwards to the API, which enforces auth itself; assets need no session.
  if (path.startsWith("/api/") || path.startsWith("/_astro/") || path === "/favicon.svg") return next();

  const { user, status } = await currentUser(ctx.request.headers);
  ctx.locals.user = user;
  if (!user) return notice(status);  // 401 not signed in, 403 not enrolled, 503 sign-in service or directory down
  if (path.startsWith("/admin") && !(user && pageAllowed(path, user))) {
    return ctx.redirect("/");
  }
  return next();
});
