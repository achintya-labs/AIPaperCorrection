import { useState, type ComponentType } from "react";
import { QueryClientProvider } from "@tanstack/react-query";
import { makeQueryClient } from "../lib/queryClient";

/** Gives the island below its own QueryClient (islands are separate React roots, so they cannot share a provider). */
export function QueryProvider({ children }: { children: React.ReactNode }) {
  const [client] = useState(makeQueryClient);
  return <QueryClientProvider client={client}>{children}</QueryClientProvider>;
}

/** Wraps an island component so it can use TanStack Query hooks. */
export function withQuery<P extends object>(Component: ComponentType<P>): ComponentType<P> {
  const Wrapped = (props: P) => (
    <QueryProvider>
      <Component {...props} />
    </QueryProvider>
  );
  Wrapped.displayName = `withQuery(${Component.displayName ?? Component.name})`;
  return Wrapped;
}
