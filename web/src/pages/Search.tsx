import { useEffect, useState, type SyntheticEvent } from "react";
import { Link, useSearchParams } from "react-router";

import { useSearch } from "@/api/hooks";
import { AssetGrid, AssetTile } from "@/components/AssetTile";
import { PageHeader } from "@/components/AppShell";
import { ErrorAlert } from "@/components/ui/Alert";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { EmptyState } from "@/components/ui/EmptyState";
import { Input } from "@/components/ui/Field";
import { formatPercent } from "@/lib/format";

const ULID = /^[0-9A-HJKMNP-TV-Z]{26}$/;

export function Search() {
  const [params, setParams] = useSearchParams();
  const similar = params.get("similar");
  const similarTo = similar && ULID.test(similar) ? similar : null;
  const search = useSearch();
  const [query, setQuery] = useState(params.get("q") ?? "");
  const { mutate } = search;

  useEffect(() => {
    const q = params.get("q")?.trim();
    if (similarTo) mutate({ similar_to: similarTo, limit: 24 });
    else if (q) mutate({ query: q.slice(0, 200), limit: 24 });
  }, [params, similarTo, mutate]);

  function submit(event: SyntheticEvent) {
    event.preventDefault();
    const q = query.trim();
    if (q) setParams({ q });
  }

  return (
    <>
      <PageHeader
        title="Search"
        description="Find images by the words in them and, when enabled, by what they show."
      />
      <form onSubmit={submit} className="flex gap-2" role="search">
        <div className="flex-1">
          <Input
            label="Search your images"
            hideLabel
            type="search"
            placeholder="e.g. invoice total, whiteboard, a red car"
            maxLength={200}
            value={query}
            onChange={(e) => {
              setQuery(e.target.value);
            }}
          />
        </div>
        <Button type="submit" busy={search.isPending} disabled={!query.trim()}>
          Search
        </Button>
      </form>

      {similarTo && (
        <p className="mt-4 text-sm text-muted">
          Images similar to{" "}
          <Link to={`/assets/${similarTo}`} className="font-mono text-accent hover:underline">
            {similarTo}
          </Link>
        </p>
      )}

      <div className="mt-6">
        {search.isError && <ErrorAlert error={search.error} title="Search failed" />}
        {search.data &&
          (search.data.items.length === 0 ? (
            <Card>
              <EmptyState title="No matches">
                Try different words, or upload more images.
              </EmptyState>
            </Card>
          ) : (
            <>
              <p className="mb-3 text-xs text-subtle">
                {search.data.items.length} result(s) · ranked by {search.data.rankers.join(" + ")}
              </p>
              <AssetGrid>
                {search.data.items.map((hit) => (
                  <AssetTile
                    key={hit.asset.id}
                    asset={hit.asset}
                    extra={`match ${formatPercent(hit.score)}`}
                  />
                ))}
              </AssetGrid>
            </>
          ))}
      </div>
    </>
  );
}
