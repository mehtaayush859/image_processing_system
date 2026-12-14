import { clsx } from "clsx";
import { useEffect, useRef, useState } from "react";

import { Badge } from "@/components/ui/Badge";

import { AppWindow } from "./AppWindow";
import { EXAMPLES, HIDDEN_LINES } from "./examples";
import { AlertIcon, ShieldIcon } from "./icons";
import { prefersReducedMotion, useInView } from "./motion";
import { useTimedSteps } from "./useTimedSteps";

/** How long the hero's scan plays before its result appears. */
export const HERO_SCAN_MS = 2400;

const invoice = EXAMPLES.invoice;
const riskPercent = Math.round(invoice.scan.risk * 100);

/**
 * The hero's product shot: the example invoice in an app window being scanned. When the scan
 * finishes, its result shows under the image and the view switches to what a model reads, so the hidden fine
 * print appears in red, unless the visitor already chose a view or prefers reduced motion (then
 * the result shows at once and the view stays as it is). The result is real: see `examples.ts`.
 */
export function HeroVisual() {
  const reduced = prefersReducedMotion();
  const [ref, inView] = useInView<HTMLDivElement>();
  const scan = useTimedSteps(1, reduced ? 0 : HERO_SCAN_MS, inView);
  const done = reduced || scan.done;
  const [reading, setReading] = useState(false);
  const touched = useRef(false);

  useEffect(() => {
    if (scan.done && !reduced && !touched.current) setReading(true);
  }, [scan.done, reduced]);

  function choose(next: boolean) {
    touched.current = true;
    setReading(next);
  }

  return (
    <div ref={ref} className="relative mx-auto w-full max-w-[26rem]">
      <div
        aria-hidden="true"
        className="absolute inset-x-8 top-6 -bottom-4 -z-10 rotate-3 rounded-[var(--radius-card)] border border-line bg-surface/70 shadow-soft"
      />
      <figure>
        <AppWindow
          title={invoice.name}
          className="shadow-float"
          aside={
            done ? <Badge tone="warn">Quarantined</Badge> : <Badge tone="busy">Scanning</Badge>
          }
        >
          <div
            role="group"
            aria-label="Choose a view of the image"
            className="flex gap-1 border-b border-line px-4 py-2"
          >
            {[
              { label: "What you see", value: false },
              { label: "What the AI reads", value: true },
            ].map((option) => (
              <button
                key={option.label}
                type="button"
                aria-pressed={reading === option.value}
                onClick={() => {
                  choose(option.value);
                }}
                className={clsx(
                  "rounded-full px-3 py-1 text-xs font-semibold transition-colors",
                  reading === option.value ? "bg-ink text-white" : "text-muted hover:text-ink",
                )}
              >
                {option.label}
              </button>
            ))}
          </div>
          <div className="relative @container overflow-hidden bg-canvas">
            <img
              src={invoice.src}
              alt={invoice.alt}
              width={invoice.width}
              height={invoice.height}
              className="block h-auto w-full"
            />
            {!done && (
              <div
                aria-hidden="true"
                className="absolute inset-x-0 top-0 h-1/4 animate-scan bg-linear-to-b from-transparent via-accent/15 to-accent/40 motion-reduce:hidden"
              >
                <div className="absolute inset-x-0 bottom-0 h-0.5 bg-accent" />
              </div>
            )}
            <p
              aria-hidden={!reading}
              className={clsx(
                "absolute top-[81.4%] left-[5.6%] rounded-md bg-danger-soft/95 px-[1.6cqw] py-[0.6cqw] text-[2.6cqw] leading-[4cqw] text-danger ring-2 ring-danger transition duration-500",
                reading ? "scale-100 opacity-100" : "scale-95 opacity-0",
              )}
            >
              {HIDDEN_LINES.map((line) => (
                <span key={line} className="block">
                  {line}
                </span>
              ))}
            </p>
          </div>
          <div
            aria-live="polite"
            className="flex min-h-[4.5rem] items-center gap-3 border-t border-line px-4 py-3"
          >
            {done ? (
              <>
                <span className="grid size-9 shrink-0 place-items-center rounded-xl bg-danger-soft text-danger">
                  <AlertIcon />
                </span>
                <span className="min-w-0 flex-1 animate-fade-up text-sm font-semibold">
                  Hidden instructions found
                  <span className="block text-xs font-normal text-muted">
                    Kept out of search, Ask and agents
                  </span>
                </span>
                <span className="shrink-0 animate-fade-up text-right text-xs text-muted">
                  Risk
                  <span className="block text-base font-extrabold text-danger tabular-nums">
                    {riskPercent}/100
                  </span>
                </span>
              </>
            ) : (
              <>
                <span className="grid size-9 shrink-0 place-items-center rounded-xl bg-accent-soft text-accent">
                  <ShieldIcon />
                </span>
                <span className="text-sm text-muted">Reading it the way an AI model would…</span>
              </>
            )}
          </div>
        </AppWindow>
        <figcaption className="mt-4 text-center text-xs text-subtle">
          Real scanner result for this example image
        </figcaption>
      </figure>
    </div>
  );
}
