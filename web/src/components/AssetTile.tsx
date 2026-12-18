import { Link } from "react-router";

import type { Asset } from "@/api/client";
import { useAssetImage } from "@/api/hooks";
import { formatBytes, formatDate } from "@/lib/format";

import { BlobImage } from "./BlobImage";
import { StatusBadge } from "./ui/Badge";

export function AssetThumb({ asset, className }: { asset: Asset; className?: string }) {
  const { data: blob } = useAssetImage(asset);
  return (
    <div className={`relative aspect-[4/3] overflow-hidden bg-canvas ${className ?? ""}`}>
      {blob ? (
        <BlobImage blob={blob} alt="" className="size-full object-contain" />
      ) : (
        <div className="grid size-full place-items-center text-xs text-subtle">
          {asset.status === "ready" ? "Loading…" : "No preview"}
        </div>
      )}
    </div>
  );
}

/** One image in a grid. `footer` sits below the card, outside its link, for actions of its own. */
export function AssetTile({ asset, footer }: { asset: Asset; footer?: React.ReactNode }) {
  return (
    <li>
      <Link
        to={`/assets/${asset.id}`}
        className="group block overflow-hidden rounded-[var(--radius-card)] border border-line bg-surface transition-shadow hover:shadow-md"
      >
        <div className="relative">
          <AssetThumb asset={asset} />
          <span className="absolute left-2.5 top-2.5">
            <StatusBadge status={asset.status} />
          </span>
        </div>
        <div className="flex items-center justify-between gap-2 px-3.5 py-3 text-xs text-muted">
          <span className="font-semibold uppercase text-ink">{asset.source_format}</span>
          <span className="hidden sm:inline">{formatBytes(asset.size_bytes)}</span>
          <span>{formatDate(asset.created_at)}</span>
        </div>
        <span className="sr-only">Open image {asset.id}</span>
      </Link>
      {footer}
    </li>
  );
}

export function AssetGrid({ children }: { children: React.ReactNode }) {
  return (
    <ul className="grid grid-cols-[repeat(auto-fill,minmax(150px,1fr))] gap-3 sm:grid-cols-[repeat(auto-fill,minmax(220px,1fr))] sm:gap-4">
      {children}
    </ul>
  );
}
