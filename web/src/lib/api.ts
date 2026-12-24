import createClient, { type Middleware } from "openapi-fetch";
import type { paths } from "./schema";

export class ApiError extends Error {
  status: number;
  detail: unknown;
  constructor(status: number, detail: unknown, message: string) {
    super(message);
    this.status = status;
    this.detail = detail;
  }
}

function isRecord(v: unknown): v is Record<string, unknown> {
  return typeof v === "object" && v !== null;
}

export function describe(detail: unknown): string {
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) {
    return detail
      .map((d) => {
        if (isRecord(d) && Array.isArray(d.loc)) return `${d.loc.slice(1).join(".")}: ${String(d.msg ?? "")}`;
        return String(d);
      })
      .join("; ");
  }
  if (isRecord(detail) && "message" in detail) return String(detail.message);
  return "Request failed";
}

/**
 * Astro's CSRF origin check also rejects body-less non-GET requests that carry no content type
 * (and, unless the host is allow-listed, it always fails). A JSON content type keeps these
 * working from any host; it stays CSRF-safe because cross-site JSON needs a CORS preflight.
 */
export function addJsonContentType(headers: Headers, method: string, hasBody: boolean): void {
  const m = method.toUpperCase();
  if (m !== "GET" && m !== "HEAD" && !hasBody && !headers.has("content-type")) headers.set("content-type", "application/json");
}

/** An expired session: the gateway shows its sign-in screen on reload. */
function sessionExpired(): never {
  window.location.reload();
  throw new ApiError(401, null, "Session expired");
}

/** Throws ApiError for a failed response (body parsed as JSON or text, like the API's `detail`). */
async function throwIfFailed(res: Response): Promise<void> {
  if (res.status === 401) sessionExpired();
  if (res.ok) return;
  const ctype = res.headers.get("content-type") ?? "";
  const body: unknown = ctype.includes("json") ? await res.json() : await res.text();
  const detail = isRecord(body) && "detail" in body ? body.detail : body;
  throw new ApiError(res.status, detail, describe(detail));
}

const middleware: Middleware = {
  onRequest({ request }) {
    addJsonContentType(request.headers, request.method, request.body != null);
    return request;
  },
  async onResponse({ response }) {
    await throwIfFailed(response);
    return response;
  },
};

/** Typed client for the API (paths from docs/openapi.json). Failures throw ApiError, so `data` is always set on success (undefined for 204). */
export function createApiClient(baseUrl = "/api", fetchFn: typeof fetch = (...a) => globalThis.fetch(...a)) {
  const c = createClient<paths>({ baseUrl, fetch: (req) => fetchFn(req) });
  c.use(middleware);
  return c;
}
export const client = createApiClient();

/** A request body that leaves out fields the server defaults (the generated schema marks defaulted fields required). */
export const withDefaults = <T>(body: Partial<T>): T => body as T;

/** The `data` of a typed-client call. Failures already threw ApiError, so it is set unless the response was 204. */
export async function unwrap<T>(call: Promise<{ data?: T }>): Promise<T> {
  return (await call).data as T;
}

/** Same-origin call to the API through the Astro proxy. Body may be JSON-able or FormData. */
export async function api<T = unknown>(path: string, init: RequestInit & { json?: unknown } = {}): Promise<T> {
  const { json, ...rest } = init;
  const headers = new Headers(rest.headers);
  if (json !== undefined) {
    headers.set("content-type", "application/json");
    rest.body = JSON.stringify(json);
  }
  addJsonContentType(headers, rest.method ?? "GET", rest.body != null);
  const res = await fetch(`/api${path}`, { ...rest, headers });
  await throwIfFailed(res);
  if (res.status === 204) return undefined as T;
  const ctype = res.headers.get("content-type") ?? "";
  return (ctype.includes("json") ? await res.json() : await res.text()) as T;
}

/** Like api(), but returns the response body as a Blob (PDFs, ZIPs). Errors are parsed like api()'s. */
export async function apiBlob(path: string, init: RequestInit & { json?: unknown } = {}): Promise<Blob> {
  const { json, ...rest } = init;
  const headers = new Headers(rest.headers);
  if (json !== undefined) {
    headers.set("content-type", "application/json");
    rest.body = JSON.stringify(json);
  }
  const res = await fetch(`/api${path}`, { ...rest, headers });
  if (res.status === 401) sessionExpired();
  if (!res.ok) {
    let detail: unknown = await res.text();
    try {
      const j: unknown = JSON.parse(detail as string);
      detail = isRecord(j) && "detail" in j ? j.detail : j;
    } catch {
      /* plain text */
    }
    throw new ApiError(res.status, detail, describe(detail));
  }
  return res.blob();
}

export const errMsg = (e: unknown) => (e instanceof Error ? e.message : String(e));
