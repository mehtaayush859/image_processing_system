/** Server state as React Query hooks: one place for keys, polling and cache updates. */
import {
  keepPreviousData,
  useInfiniteQuery,
  useMutation,
  useQuery,
  useQueryClient,
  skipToken,
  type QueryClient,
} from "@tanstack/react-query";

import { pngFromBase64, type TransformSpec } from "@/lib/transform";
import {
  api,
  rawFetch,
  setCsrfToken,
  unwrap,
  type AgentRun,
  type AgentRunList,
  type Asset,
  type AssetPage,
  type AuthConfig,
  type Me,
  type NewKey,
  type SearchBody,
  type TransformOut,
} from "./client";
import { ApiError } from "./errors";

export const keys = {
  me: ["me"] as const,
  authConfig: ["auth-config"] as const,
  assets: ["assets"] as const,
  asset: (id: string) => ["assets", id] as const,
  scan: (id: string) => ["assets", id, "scan"] as const,
  apiKeys: ["api-keys"] as const,
  search: (body: SearchBody | null) => ["search", body] as const,
  agentRuns: ["agent-runs"] as const,
  agentRun: (id: string) => ["agent-runs", id] as const,
};

export const PAGE_SIZE = 24;
export const POLL_MS = 2000;
export const AGENT_POLL_MS = 1000;

export const isPending = (asset: Asset): boolean => asset.status === "received";

/** Remember who is signed in (and their CSRF token) after /me or /auth/verify. */
export function rememberSession(client: QueryClient, me: Me | null): void {
  setCsrfToken(me?.csrf_token ?? null);
  client.setQueryData(keys.me, me);
}

// --- session ------------------------------------------------------------------------------------

/**
 * Who may sign up and whom to contact, for page copy. Fixed per deployment, so fetched once.
 * Until it loads (or if it fails) the pages word things for invite-only: the cautious reading.
 */
export function useAuthConfig() {
  const query = useQuery({
    queryKey: keys.authConfig,
    queryFn: async (): Promise<AuthConfig> => unwrap(api.GET("/v1/auth/config")),
    staleTime: Infinity,
    retry: false,
  });
  return {
    inviteOnly: query.data?.signup !== "open",
    contactEmail: query.data?.contact_email ?? null,
  };
}

/** The signed-in user, or null when signed out (a 401 is an answer here, not an error). */
export function useMe() {
  return useQuery({
    queryKey: keys.me,
    queryFn: async (): Promise<Me | null> => {
      try {
        const me = await unwrap(api.GET("/v1/me"));
        setCsrfToken(me.csrf_token);
        return me;
      } catch (error) {
        if (error instanceof ApiError && error.status === 401) {
          setCsrfToken(null);
          return null;
        }
        throw error;
      }
    },
    staleTime: 60_000,
    retry: false,
  });
}

export function useRequestLink() {
  return useMutation({
    mutationFn: (email: string) => unwrap(api.POST("/v1/auth/magic-link", { body: { email } })),
  });
}

export function useVerify() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (token: string) => unwrap(api.POST("/v1/auth/verify", { body: { token } })),
    onSuccess: (me) => {
      client.clear();
      rememberSession(client, me);
    },
  });
}

export function useSignOut(everywhere = false) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: () => unwrap(api.POST(everywhere ? "/v1/auth/logout-all" : "/v1/auth/logout")),
    onSettled: () => {
      client.clear();
      rememberSession(client, null);
    },
  });
}

/** Erase the account and everything it owns; the server also ends every session. */
export function useDeleteAccount() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (confirmEmail: string) =>
      unwrap(api.DELETE("/v1/me", { body: { confirm_email: confirmEmail } })),
    onSuccess: () => {
      client.clear();
      rememberSession(client, null);
    },
  });
}

// --- assets -------------------------------------------------------------------------------------

export function useAssets() {
  return useInfiniteQuery({
    queryKey: keys.assets,
    queryFn: ({ pageParam }): Promise<AssetPage> =>
      unwrap(
        api.GET("/v1/assets", {
          params: { query: { limit: PAGE_SIZE, ...(pageParam ? { cursor: pageParam } : {}) } },
        }),
      ),
    initialPageParam: null as string | null,
    getNextPageParam: (last) => last.next_cursor,
    // Poll while anything is still being scanned; stop once every image has settled.
    refetchInterval: (query) =>
      query.state.data?.pages.some((p) => p.items.some(isPending)) ? POLL_MS : false,
  });
}

export function useAsset(id: string) {
  return useQuery({
    queryKey: keys.asset(id),
    queryFn: () => unwrap(api.GET("/v1/assets/{asset_id}", { params: { path: { asset_id: id } } })),
    refetchInterval: (query) => (query.state.data && isPending(query.state.data) ? POLL_MS : false),
  });
}

export function useScanReport(id: string, enabled: boolean) {
  return useQuery({
    queryKey: keys.scan(id),
    queryFn: () =>
      unwrap(api.GET("/v1/assets/{asset_id}/scan", { params: { path: { asset_id: id } } })),
    enabled,
  });
}

/** Ask the operator to look at a quarantine (one open request per image). */
export function useRequestReview(id: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: () =>
      unwrap(api.POST("/v1/assets/{asset_id}/review", { params: { path: { asset_id: id } } })),
    onSuccess: () => client.invalidateQueries({ queryKey: keys.scan(id) }),
  });
}

export function useUpload() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: async (file: File): Promise<Asset> => {
      const form = new FormData();
      form.append("image", file, file.name);
      const response = await rawFetch("/v1/assets", { method: "POST", body: form });
      return (await response.json()) as Asset;
    },
    onSuccess: () => client.invalidateQueries({ queryKey: keys.assets }),
  });
}

export function useDeleteAsset() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (id: string) =>
      unwrap(api.DELETE("/v1/assets/{asset_id}", { params: { path: { asset_id: id } } })),
    onSuccess: (_, id) => {
      client.removeQueries({ queryKey: keys.asset(id) });
      return client.invalidateQueries({ queryKey: keys.assets });
    },
  });
}

/**
 * A ready image's bytes (the API needs the session cookie, so a plain <img src> cannot fetch them).
 * Render them with <BlobImage>, which owns the short-lived blob: URL.
 */
export function useAssetImage(asset: Asset | undefined) {
  const id = asset?.status === "ready" ? asset.id : null;
  return useQuery({
    queryKey: ["assets", id, "content"],
    queryFn: async () => (await rawFetch(`/v1/assets/${id ?? ""}/content`)).blob(),
    enabled: id !== null,
    staleTime: Infinity,
    gcTime: 5 * 60_000,
  });
}

// --- tools -------------------------------------------------------------------------------------

export interface TransformResult {
  image: Blob;
  thumbnail: Blob | null;
  width: number;
  height: number;
}

/** Transform image bytes on the server (stateless: nothing is stored in the library). */
export function useTransform() {
  return useMutation({
    mutationFn: async ({
      source,
      spec,
    }: {
      source: Blob;
      spec: TransformSpec;
    }): Promise<TransformResult> => {
      const form = new FormData();
      form.append("image", source, "image");
      form.append("spec", JSON.stringify(spec));
      const response = await rawFetch("/v1/transform", { method: "POST", body: form });
      const out = (await response.json()) as TransformOut;
      return {
        image: pngFromBase64(out.image),
        thumbnail: out.thumbnail ? pngFromBase64(out.thumbnail) : null,
        width: out.width,
        height: out.height,
      };
    },
  });
}

// --- search and ask -----------------------------------------------------------------------------

/**
 * Search as a query keyed by its request: Back and Forward reuse results, and "show more" keeps
 * the current ones on screen while the longer list loads. Off while there is nothing to search.
 */
export function useSearch(body: SearchBody | null) {
  return useQuery({
    queryKey: keys.search(body),
    queryFn: body ? () => unwrap(api.POST("/v1/search", { body })) : skipToken,
    placeholderData: keepPreviousData,
  });
}

export function useAsk() {
  return useMutation({
    mutationFn: (question: string) => unwrap(api.POST("/v1/ask", { body: { question } })),
  });
}

// --- API keys -----------------------------------------------------------------------------------

export function useApiKeys() {
  return useQuery({
    queryKey: keys.apiKeys,
    queryFn: async () => (await unwrap(api.GET("/v1/keys"))).items,
  });
}

export function useCreateKey() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (body: NewKey) => unwrap(api.POST("/v1/keys", { body })),
    onSuccess: () => client.invalidateQueries({ queryKey: keys.apiKeys }),
  });
}

export function useRevokeKey() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (id: string) =>
      unwrap(api.DELETE("/v1/keys/{key_id}", { params: { path: { key_id: id } } })),
    onSuccess: () => client.invalidateQueries({ queryKey: keys.apiKeys }),
  });
}

// --- agent --------------------------------------------------------------------------------------

export const isActive = (run: AgentRun): boolean =>
  run.status === "running" || run.status === "awaiting_approval";

const OFF: AgentRunList = { enabled: false, items: [] };

/** Whether the agent is on, and the user's recent runs (404: this server has no agent routes). */
export function useAgentRuns() {
  return useQuery({
    queryKey: keys.agentRuns,
    queryFn: async (): Promise<AgentRunList> => {
      try {
        return await unwrap(api.GET("/v1/agent/runs"));
      } catch (error) {
        if (error instanceof ApiError && error.status === 404) return OFF;
        throw error;
      }
    },
  });
}

/** One run, polled while it is working or waiting (a card can expire while it waits). */
export function useAgentRun(id: string | null) {
  return useQuery({
    queryKey: keys.agentRun(id ?? ""),
    queryFn: id
      ? () => unwrap(api.GET("/v1/agent/runs/{run_id}", { params: { path: { run_id: id } } }))
      : skipToken,
    refetchInterval: (query) =>
      query.state.data && isActive(query.state.data) ? AGENT_POLL_MS : false,
  });
}

export function useStartRun() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (task: string) => unwrap(api.POST("/v1/agent/runs", { body: { task } })),
    onSuccess: (run) => {
      client.setQueryData(keys.agentRun(run.id), run);
      return client.invalidateQueries({ queryKey: keys.agentRuns, exact: true });
    },
  });
}

export function useDecide() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({ run, callId, approve }: { run: string; callId: string; approve: boolean }) =>
      unwrap(
        api.POST(approve ? "/v1/agent/runs/{run_id}/approve" : "/v1/agent/runs/{run_id}/deny", {
          params: { path: { run_id: run } },
          body: { call_id: callId },
        }),
      ),
    onSuccess: (run) => {
      client.setQueryData(keys.agentRun(run.id), run);
    },
    // A stale card (409) or any other failure: show the run as it is now.
    onError: (_, { run }) => client.invalidateQueries({ queryKey: keys.agentRun(run) }),
  });
}

/** The bytes of image ``n`` a run made (cookie auth, so not a plain link). */
export async function fetchAgentOutput(runId: string, n: number): Promise<Blob> {
  return (await rawFetch(`/v1/agent/runs/${runId}/outputs/${String(n)}`)).blob();
}
