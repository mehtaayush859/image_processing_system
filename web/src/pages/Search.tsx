import { useState, type SyntheticEvent } from "react";
import { Link, useSearchParams } from "react-router";

import { useSearch } from "@/api/hooks";
import { AssetGrid, AssetTile } from "@/components/AssetTile";
import { PageHeader } from "@/components/AppShell";
import { Alert, ErrorAlert } from "@/components/ui/Alert";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { EmptyState } from "@/components/ui/EmptyState";
import { Input } from "@/components/ui/Field";
import {
  FIRST_PAGE,
  matchReasons,
  MAX_QUERY,
  MAX_RESULTS,
  readSearch,
  toSearchBody,
  writeSearch,
  type SearchState,
} from "@/lib/searchState";

export function Search() {
  const [params, setParams] = useSearchParams();
  const state = readSearch(params);
  const url = params.toString();
  // "Show more" belongs to one search: a new search (a new URL) starts with the first page again.
  const [expandedFor, setExpandedFor] = useState<string | null>(null);
  const limit = expandedFor === url ? MAX_RESULTS : FIRST_PAGE;
  const search = useSearch(toSearchBody(state, limit));

  function go(next: SearchState) {
    setParams(writeSearch(next));
  }

  const data = search.isError ? undefined : search.data;
  const similarEnabled = data?.rankers.includes("vector") ?? false;
  const backwards = state.after !== null && state.before !== null && state.before < state.after;

  return (
    <>
      <PageHeader
        title="Search"
        description="Find images by the words in them and, when enabled, by what they show."
      />
      <QueryForm
        key={state.q} // Back/Forward to another search refills the box
        initial={state.q}
        busy={search.isFetching}
        onSearch={(q) => {
          go({ ...state, q, similar: null });
        }}
      />

      <fieldset className="mt-4 flex flex-wrap items-end gap-4">
        <legend className="sr-only">Filters</legend>
        <Input
          label="Uploaded from"
          type="date"
          value={state.after ?? ""}
          onChange={(e) => {
            go({ ...state, after: e.target.value || null });
          }}
        />
        <Input
          label="Uploaded until"
          type="date"
          value={state.before ?? ""}
          error={backwards ? "Must be on or after the start date" : null}
          onChange={(e) => {
            go({ ...state, before: e.target.value || null });
          }}
        />
        <label className="flex h-10 items-center gap-2 text-sm">
          <input
            type="checkbox"
            checked={state.clean}
            onChange={(e) => {
              go({ ...state, clean: e.target.checked });
            }}
          />
          Only images with no scanner findings
        </label>
        {(state.after !== null || state.before !== null || state.clean) && (
          <Button
            variant="ghost"
            size="sm"
            onClick={() => {
              go({ ...state, after: null, before: null, clean: false });
            }}
          >
            Clear filters
          </Button>
        )}
      </fieldset>

      {state.similar && (
        <p className="mt-4 text-sm text-muted">
          Images similar to{" "}
          <Link to={`/assets/${state.similar}`} className="font-mono text-accent hover:underline">
            {state.similar}
          </Link>
        </p>
      )}

      <div className="mt-6" aria-busy={search.isFetching}>
        {search.isError && <ErrorAlert error={search.error} title="Search failed" />}
        {data && !state.similar && !similarEnabled && (
          <div className="mb-4">
            <Alert>
              Image similarity is not enabled on this server, so only the words in your images are
              searched.
            </Alert>
          </div>
        )}
        {data &&
          (data.items.length === 0 ? (
            <Card>
              <EmptyState title="No matches">
                Only close matches are shown. Try other words or fewer filters, or upload more
                images.
              </EmptyState>
            </Card>
          ) : (
            <>
              <p className="mb-3 text-xs text-subtle" aria-live="polite">
                {data.items.length} result(s), best first
              </p>
              <AssetGrid>
                {data.items.map((hit) => (
                  <AssetTile
                    key={hit.asset.id}
                    asset={hit.asset}
                    footer={
                      <div className="mt-1.5 flex items-center justify-between gap-2 px-1 text-xs">
                        <span className="text-muted">{matchReasons(hit).join(" · ")}</span>
                        {similarEnabled && (
                          <Link
                            to={`/search?${writeSearch({ ...state, q: "", similar: hit.asset.id }).toString()}`}
                            aria-label={`Find similar to image ${hit.asset.id}`}
                            className="font-semibold text-accent hover:underline"
                          >
                            Find similar
                          </Link>
                        )}
                      </div>
                    }
                  />
                ))}
              </AssetGrid>
              <div className="mt-6 flex justify-center text-sm text-muted">
                {limit === FIRST_PAGE && data.items.length === FIRST_PAGE && (
                  <Button
                    variant="secondary"
                    busy={search.isFetching}
                    onClick={() => {
                      setExpandedFor(url);
                    }}
                  >
                    Show more results
                  </Button>
                )}
                {limit === MAX_RESULTS && data.items.length === MAX_RESULTS && (
                  <p>Showing the top {MAX_RESULTS}. Add words or filters to narrow the search.</p>
                )}
              </div>
            </>
          ))}
      </div>
    </>
  );
}

function QueryForm({
  initial,
  busy,
  onSearch,
}: {
  initial: string;
  busy: boolean;
  onSearch: (q: string) => void;
}) {
  const [query, setQuery] = useState(initial);

  function submit(event: SyntheticEvent) {
    event.preventDefault();
    const q = query.trim();
    if (q) onSearch(q);
  }

  return (
    <form onSubmit={submit} className="flex gap-2" role="search">
      <div className="flex-1">
        <Input
          label="Search your images"
          hideLabel
          type="search"
          placeholder="e.g. invoice total, whiteboard, a red car"
          maxLength={MAX_QUERY}
          value={query}
          onChange={(e) => {
            setQuery(e.target.value);
          }}
        />
      </div>
      <Button type="submit" busy={busy} disabled={!query.trim()}>
        Search
      </Button>
    </form>
  );
}
