import { test } from "node:test";
import assert from "node:assert/strict";
import { shouldRetry } from "./queryClient.ts";
import { ApiError } from "./api.ts";

test("client errors are not retried", () => {
  assert.equal(shouldRetry(0, new ApiError(404, "nope", "nope")), false);
  assert.equal(shouldRetry(0, new ApiError(409, null, "conflict")), false);
});

test("server and network errors are retried once", () => {
  assert.equal(shouldRetry(0, new ApiError(500, null, "boom")), true);
  assert.equal(shouldRetry(0, new TypeError("network")), true);
  assert.equal(shouldRetry(1, new ApiError(500, null, "boom")), false);
});
