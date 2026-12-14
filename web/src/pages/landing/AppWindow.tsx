import { clsx } from "clsx";
import type { ReactNode } from "react";

/**
 * A desktop-app window frame (traffic lights, title, optional controls) around a product mockup,
 * so demos read as the product rather than as loose pictures.
 */
export function AppWindow({
  title,
  aside,
  children,
  className,
}: {
  title: string;
  aside?: ReactNode;
  children: ReactNode;
  className?: string;
}) {
  return (
    <div
      className={clsx(
        "overflow-hidden rounded-[var(--radius-card)] border border-line bg-surface shadow-lift",
        className,
      )}
    >
      <div className="flex h-11 items-center gap-3 border-b border-line bg-canvas/70 px-4">
        <span aria-hidden="true" className="flex gap-1.5">
          <span className="size-2.5 rounded-full bg-[#ff5f57]" />
          <span className="size-2.5 rounded-full bg-[#febc2e]" />
          <span className="size-2.5 rounded-full bg-[#28c840]" />
        </span>
        <span className="min-w-0 truncate font-mono text-xs text-muted">{title}</span>
        {aside && <span className="ml-auto shrink-0">{aside}</span>}
      </div>
      {children}
    </div>
  );
}
