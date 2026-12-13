import { clsx } from "clsx";
import { useMemo, useState } from "react";

import type { AssetStatus } from "@/api/client";
import { describeError } from "@/api/errors";
import { useAssets, useUpload } from "@/api/hooks";
import { AssetGrid, AssetTile } from "@/components/AssetTile";
import { PageHeader } from "@/components/AppShell";
import { Dropzone } from "@/components/Dropzone";
import { Alert, ErrorAlert } from "@/components/ui/Alert";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { EmptyState } from "@/components/ui/EmptyState";
import { Spinner } from "@/components/ui/Spinner";

type Filter = "all" | AssetStatus;

const FILTERS: { id: Filter; label: string }[] = [
  { id: "all", label: "All" },
  { id: "ready", label: "Ready" },
  { id: "received", label: "Processing" },
  { id: "quarantined", label: "Quarantined" },
  { id: "rejected", label: "Rejected" },
];

interface Failure {
  name: string;
  reason: string;
}

export function Library() {
  const assets = useAssets();
  const upload = useUpload();
  const [filter, setFilter] = useState<Filter>("all");
  const [uploading, setUploading] = useState(0);
  const [failures, setFailures] = useState<Failure[]>([]);

  const items = useMemo(() => assets.data?.pages.flatMap((p) => p.items) ?? [], [assets.data]);
  const shown = filter === "all" ? items : items.filter((a) => a.status === filter);

  async function uploadAll(files: File[]) {
    setFailures([]);
    setUploading(files.length);
    // One at a time: the server rate-limits per key, and progress stays readable.
    for (const file of files) {
      try {
        await upload.mutateAsync(file);
      } catch (error) {
        setFailures((f) => [...f, { name: file.name, reason: describeError(error) }]);
      }
      setUploading((n) => n - 1);
    }
  }

  return (
    <>
      <PageHeader
        title="Your images"
        description="Uploads are stripped of metadata, re-encoded and scanned before they're ready."
      />
      <div className="flex flex-col gap-6">
        <Dropzone onFiles={(files) => void uploadAll(files)} busy={uploading > 0} />
        {uploading > 0 && <Alert tone="info">Uploading {uploading} image(s)…</Alert>}
        {failures.length > 0 && (
          <Alert tone="error" title="Some images weren't uploaded">
            <ul className="mt-1 list-disc pl-5">
              {failures.map((f, i) => (
                <li key={`${f.name}-${String(i)}`}>
                  <span className="font-medium">{f.name}</span>: {f.reason}
                </li>
              ))}
            </ul>
          </Alert>
        )}

        <div role="group" aria-label="Filter by status" className="flex flex-wrap gap-2">
          {FILTERS.map((f) => (
            <button
              key={f.id}
              type="button"
              aria-pressed={filter === f.id}
              onClick={() => {
                setFilter(f.id);
              }}
              className={clsx(
                "rounded-full border px-3.5 py-1.5 text-sm font-medium transition-colors",
                filter === f.id
                  ? "border-ink bg-ink text-white"
                  : "border-line bg-surface text-muted hover:text-ink",
              )}
            >
              {f.label}
            </button>
          ))}
        </div>

        {assets.isPending ? (
          <div className="flex justify-center py-12">
            <Spinner label="Loading your images…" />
          </div>
        ) : assets.isError ? (
          <ErrorAlert error={assets.error} title="Can't load your images" />
        ) : shown.length === 0 ? (
          <Card>
            <EmptyState title={items.length ? "Nothing matches this filter" : "No images yet"}>
              {items.length
                ? "Try another filter."
                : "Upload one above. You can then search it, ask questions about it and download a clean copy."}
            </EmptyState>
          </Card>
        ) : (
          <AssetGrid>
            {shown.map((asset) => (
              <AssetTile key={asset.id} asset={asset} />
            ))}
          </AssetGrid>
        )}

        {assets.hasNextPage && (
          <div className="flex justify-center">
            <Button
              variant="secondary"
              busy={assets.isFetchingNextPage}
              onClick={() => void assets.fetchNextPage()}
            >
              Load more
            </Button>
          </div>
        )}
      </div>
    </>
  );
}
