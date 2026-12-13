import { MutationCache, QueryCache, QueryClient } from "@tanstack/react-query";

import { setCsrfToken } from "./api/client";
import { ApiError } from "./api/errors";
import { keys } from "./api/hooks";

/**
 * One client per app. A 401 anywhere means the session ended (expired, signed out elsewhere):
 * forget the user, and RequireAuth sends them to sign in. Client errors are not retried.
 */
export function createQueryClient(): QueryClient {
  const client: QueryClient = new QueryClient({
    queryCache: new QueryCache({
      onError: (error) => {
        signedOut(error);
      },
    }),
    mutationCache: new MutationCache({
      onError: (error) => {
        signedOut(error);
      },
    }),
    defaultOptions: {
      queries: {
        retry: (count, error) => !(error instanceof ApiError && error.status < 500) && count < 2,
        refetchOnWindowFocus: false,
      },
    },
  });
  function signedOut(error: unknown): void {
    if (error instanceof ApiError && error.status === 401) {
      setCsrfToken(null);
      client.setQueryData(keys.me, null);
    }
  }
  return client;
}
