import { clsx } from "clsx";

/** The SightGuard mark and name. The mark is decorative; the visible name is the accessible text. */
export function Logo({ size = "md", className }: { size?: "md" | "lg"; className?: string }) {
  return (
    <span className={clsx("flex items-center gap-2 font-bold tracking-tight", className)}>
      <span
        aria-hidden="true"
        className={clsx(
          "grid place-items-center rounded-lg bg-accent text-xs text-white",
          size === "lg" ? "size-8" : "size-7",
        )}
      >
        SG
      </span>
      SightGuard
    </span>
  );
}
