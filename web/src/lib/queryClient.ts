import { QueryClient } from "@tanstack/react-query";
import { ApiError } from "./api.ts";

/** Retry a failed read once, but never a client error (4xx): it would fail the same way again. */
export function shouldRetry(failureCount: number, error: unknown): boolean {
  if (error instanceof ApiError && error.status >= 400 && error.status < 500) return false;
  return failureCount < 1;
}

/** Every Astro island is its own React root, so each one gets its own client (and cache). */
export function makeQueryClient(): QueryClient {
  return new QueryClient({
    defaultOptions: {
      queries: {
        retry: shouldRetry,
        // The screens poll where they need to; a refetch on every tab switch would only add noise.
        refetchOnWindowFocus: false,
        staleTime: 0,
      },
      mutations: { retry: false },
    },
  });
}
