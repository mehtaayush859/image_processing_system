import { clsx } from "clsx";

import type { AssetStatus } from "@/api/client";

type Tone = "ok" | "warn" | "busy" | "danger" | "neutral";

const TONES: Record<Tone, string> = {
  ok: "text-ok",
  warn: "text-warn",
  busy: "text-busy",
  danger: "text-danger",
  neutral: "text-muted",
};

const DOTS: Record<Tone, string> = {
  ok: "bg-ok",
  warn: "bg-warn",
  busy: "bg-busy animate-pulse",
  danger: "bg-danger",
  neutral: "bg-subtle",
};

export function Badge({ tone, children }: { tone: Tone; children: string }) {
  return (
    <span
      className={clsx(
        "inline-flex items-center gap-1.5 rounded-full border border-line bg-surface px-2.5 py-0.5",
        "text-xs font-semibold",
        TONES[tone],
      )}
    >
      <span aria-hidden="true" className={clsx("size-1.5 rounded-full", DOTS[tone])} />
      {children}
    </span>
  );
}

export const STATUS: Record<AssetStatus, { label: string; tone: Tone }> = {
  received: { label: "Processing", tone: "busy" },
  ready: { label: "Ready", tone: "ok" },
  quarantined: { label: "Quarantined", tone: "warn" },
  rejected: { label: "Rejected", tone: "danger" },
};

export function StatusBadge({ status }: { status: string }) {
  const known = STATUS[status as AssetStatus] as (typeof STATUS)[AssetStatus] | undefined;
  return <Badge tone={known?.tone ?? "neutral"}>{known?.label ?? status}</Badge>;
}
