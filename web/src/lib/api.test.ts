import test from "node:test";
import assert from "node:assert/strict";
import { ApiError, api, apiBlob, createApiClient, describe, errMsg, unwrap } from "./api.ts";

type Call = { url: string; method: string; headers: Headers; body: string | null };

/** Stubs fetch with canned responses and records what was sent. */
function stub(...responses: Response[]) {
  const calls: Call[] = [];
  const g = globalThis as unknown as { fetch: unknown; window?: unknown };
  const realFetch = g.fetch;
  g.fetch = async (input: RequestInfo | URL, init?: RequestInit) => {
    const req = new Request(input instanceof Request ? input : new URL(String(input), "http://x"), init);
    calls.push({ url: req.url, method: req.method, headers: req.headers, body: (await req.text()) || null });
    return responses.shift() ?? new Response("{}", { headers: { "content-type": "application/json" } });
  };
  let reloads = 0;
  g.window = {
    location: {
      reload: () => {
        reloads++;
      },
    },
  };
  return {
    calls,
    reloads: () => reloads,
    restore: () => {
      g.fetch = realFetch;
      delete g.window;
    },
  };
}
const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
const client = () => createApiClient("http://x/api");

test("describe formats strings, validation lists and message objects", () => {
  assert.equal(describe("nope"), "nope");
  assert.equal(describe([{ loc: ["body", "name"], msg: "required" }, "x"]), "name: required; x");
  assert.equal(describe({ message: "m" }), "m");
  assert.equal(describe(null), "Request failed");
  assert.equal(errMsg(new Error("e")), "e");
});

test("typed client: body-less POST gets a JSON content type, GET does not", async () => {
  const s = stub(json({ queued: 1 }), json([]));
  try {
    const r = await unwrap(client().POST("/exams/{exam_id}/queue", { params: { path: { exam_id: 3 } } }));
    assert.deepEqual(r, { queued: 1 });
    assert.equal(s.calls[0].url, "http://x/api/exams/3/queue");
    assert.equal(s.calls[0].method, "POST");
    assert.equal(s.calls[0].headers.get("content-type"), "application/json");
    await client().GET("/exams");
    assert.equal(s.calls[1].method, "GET");
    assert.equal(s.calls[1].headers.has("content-type") && s.calls[1].body !== null, false);
  } finally {
    s.restore();
  }
});

test("typed client: JSON body and query string are sent", async () => {
  const s = stub(json({ id: 1, name: "E", ta_locked: false }, 201));
  try {
    await client().POST("/exams", { body: { name: "E" } });
    assert.equal(s.calls[0].body, '{"name":"E"}');
    await client()
      .GET("/submissions", { params: { query: { exam_id: 2, scope: "exam" } } })
      .catch(() => {});
    assert.equal(new URL(s.calls[1].url).search, "?exam_id=2&scope=exam");
  } finally {
    s.restore();
  }
});

test("typed client: errors become ApiError with the described detail", async () => {
  const s = stub(
    json({ detail: "needs force" }, 409),
    json({ detail: [{ loc: ["body", "name"], msg: "bad" }] }, 422),
    new Response("boom", { status: 500 }),
  );
  try {
    await assert.rejects(client().DELETE("/exams/{exam_id}", { params: { path: { exam_id: 1 } } }), (e: unknown) => {
      assert.ok(e instanceof ApiError);
      assert.equal(e.status, 409);
      assert.equal(e.message, "needs force");
      return true;
    });
    await assert.rejects(client().POST("/exams", { body: { name: "" } }), { message: "name: bad" });
    await assert.rejects(client().GET("/exams"), (e: unknown) => e instanceof ApiError && e.status === 500 && e.message === "boom");
  } finally {
    s.restore();
  }
});

test("typed client: 401 reloads the page and throws 'Session expired'", async () => {
  const s = stub(new Response("", { status: 401 }));
  try {
    await assert.rejects(
      client().GET("/exams"),
      (e: unknown) => e instanceof ApiError && e.status === 401 && e.message === "Session expired",
    );
    assert.equal(s.reloads(), 1);
  } finally {
    s.restore();
  }
});

test("typed client: 204 gives undefined data", async () => {
  const s = stub(new Response(null, { status: 204 }));
  try {
    assert.equal(await unwrap(client().DELETE("/exams/{exam_id}", { params: { path: { exam_id: 1 } } })), undefined);
  } finally {
    s.restore();
  }
});

test("api(): same URL prefix, json option, content type on body-less non-GET, 204, errors", async () => {
  const s = stub(
    json({ ok: 1 }),
    json({}),
    new Response(null, { status: 204 }),
    json({ detail: "bad" }, 400),
    new Response("", { status: 401 }),
  );
  try {
    assert.deepEqual(await api("/x", { method: "POST", json: { a: 1 } }), { ok: 1 });
    assert.equal(s.calls[0].url, "http://x/api/x");
    assert.equal(s.calls[0].body, '{"a":1}');
    await api("/y", { method: "DELETE" });
    assert.equal(s.calls[1].headers.get("content-type"), "application/json");
    assert.equal(await api("/z", { method: "DELETE" }), undefined);
    await assert.rejects(api("/w"), { message: "bad", status: 400 });
    await assert.rejects(api("/v"), { message: "Session expired", status: 401 });
    assert.equal(s.reloads(), 1);
  } finally {
    s.restore();
  }
});

test("apiBlob(): returns the blob, parses JSON or text errors", async () => {
  const s = stub(new Response("pdf-bytes"), json({ detail: "gone" }, 404), new Response("plain", { status: 500 }));
  try {
    assert.equal(await (await apiBlob("/f")).text(), "pdf-bytes");
    await assert.rejects(apiBlob("/g"), { message: "gone", status: 404 });
    await assert.rejects(apiBlob("/h"), { message: "plain", status: 500 });
  } finally {
    s.restore();
  }
});
