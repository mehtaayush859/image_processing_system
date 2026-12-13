import { clsx } from "clsx";
import type { ReactNode } from "react";

import { describeError } from "@/api/errors";

const TONES = {
  error: "border-danger/30 bg-danger-soft text-danger",
  warn: "border-warn/30 bg-warn-soft text-warn",
  info: "border-accent/20 bg-accent-soft text-accent-strong",
  ok: "border-ok/30 bg-ok-soft text-ok",
} as const;

export function Alert({
  tone = "info",
  title,
  children,
}: {
  tone?: keyof typeof TONES;
  title?: string;
  children?: ReactNode;
}) {
  return (
    <div
      role={tone === "error" ? "alert" : "status"}
      className={clsx("rounded-[var(--radius-field)] border px-4 py-3 text-sm", TONES[tone])}
    >
      {title && <p className="font-semibold">{title}</p>}
      {children && <div className={clsx(title && "mt-0.5")}>{children}</div>}
    </div>
  );
}

/** A failed request, in words, with its request ID so a bug report can be traced (M9). */
export function ErrorAlert({ error, title }: { error: unknown; title?: string }) {
  const requestId =
    typeof error === "object" && error !== null && "requestId" in error
      ? (error as { requestId: string | null }).requestId
      : null;
  return (
    <Alert tone="error" {...(title ? { title } : {})}>
      {describeError(error)}
      {requestId && (
        <span className="mt-1 block font-mono text-xs opacity-80">Request ID: {requestId}</span>
      )}
    </Alert>
  );
}
