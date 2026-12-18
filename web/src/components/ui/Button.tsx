import { clsx } from "clsx";
import type { ButtonHTMLAttributes } from "react";

import { Spinner } from "./Spinner";

type Variant = "primary" | "secondary" | "ghost" | "danger";

const VARIANTS: Record<Variant, string> = {
  primary: "bg-accent text-white hover:bg-accent-strong",
  secondary: "border border-line bg-surface text-ink hover:border-line-strong",
  ghost: "text-muted hover:bg-line/50 hover:text-ink",
  danger: "bg-danger text-white hover:bg-danger/90",
};

type Size = "sm" | "md";

/** The pill classes of a button, for links that should look like one (e.g. a call to action). */
export function buttonStyles(variant: Variant = "primary", size: Size = "md"): string {
  return clsx(
    "inline-flex shrink-0 items-center justify-center gap-2 whitespace-nowrap rounded-full font-semibold transition-colors",
    size === "sm" ? "h-8 px-3 text-xs" : "h-10 px-5 text-sm",
    VARIANTS[variant],
  );
}

export interface ButtonProps extends ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: Variant;
  size?: Size;
  busy?: boolean;
}

/** A pill button. `busy` disables it and shows a spinner, so a slow request is never sent twice. */
export function Button({
  variant = "primary",
  size = "md",
  busy = false,
  disabled,
  className,
  children,
  type = "button",
  ...rest
}: ButtonProps) {
  return (
    <button
      type={type}
      disabled={disabled === true || busy}
      aria-busy={busy || undefined}
      className={clsx(
        buttonStyles(variant, size),
        "disabled:cursor-not-allowed disabled:opacity-60",
        className,
      )}
      {...rest}
    >
      {busy && <Spinner size="sm" />}
      {children}
    </button>
  );
}
