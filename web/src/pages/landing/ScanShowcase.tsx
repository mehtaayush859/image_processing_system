import { clsx } from "clsx";

import { Badge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";

import { AppWindow } from "./AppWindow";
import { EXAMPLES, INVOICE_FINDINGS, QUARANTINE_AT, SCAN_VIEWS, type Example } from "./examples";
import { AlertIcon, CheckIcon } from "./icons";
import { useInView } from "./motion";
import { useTimedSteps } from "./useTimedSteps";

/** How long the scanner "reads" each view in this replay. */
export const VIEW_MS = 240;

const RISK_WIDTH = "w-[93%]"; // = the invoice's measured risk (0.93); a test keeps them equal.

/**
 * Two uploads scanned side by side, starting when the section scrolls into view: a clean shipping
 * label and the invoice with hidden fine print. Each card fills one segment per view the scanner
 * reads, then shows the verdict; "Scan again" replays both. The verdicts are the real ones.
 */
export function ScanShowcase() {
  const [ref, inView] = useInView<HTMLDivElement>();
  const scan = useTimedSteps(SCAN_VIEWS, VIEW_MS, inView);

  return (
    <div ref={ref}>
      <div className="grid gap-6 lg:grid-cols-2">
        <ScanCard example={EXAMPLES.label} step={scan.step} done={scan.done} />
        <ScanCard example={EXAMPLES.invoice} step={scan.step} done={scan.done} />
      </div>
      <div className="mt-8 flex flex-col items-center gap-3 text-center">
        <Button variant="secondary" onClick={scan.restart} disabled={!scan.done}>
          Scan again
        </Button>
        <p className="max-w-xl text-xs text-subtle">
          A replay of the real results for these two images. In the app the scan runs on the server,
          in a sandbox, before anything else can use an upload.
        </p>
      </div>
    </div>
  );
}

function ScanCard({ example, step, done }: { example: Example; step: number; done: boolean }) {
  const quarantined = example.scan.verdict === "quarantined";
  return (
    <AppWindow
      title={example.name}
      className="flex flex-col"
      aside={
        done ? (
          <Badge tone={quarantined ? "warn" : "ok"}>{quarantined ? "Quarantined" : "Ready"}</Badge>
        ) : (
          <Badge tone="busy">Processing</Badge>
        )
      }
    >
      <div className="relative flex h-72 items-center justify-center overflow-hidden bg-canvas p-5">
        <img
          src={example.src}
          alt={example.alt}
          width={example.width}
          height={example.height}
          className="max-h-full w-auto max-w-full rounded-md shadow-soft"
        />
        {!done && (
          <div
            aria-hidden="true"
            className="absolute inset-x-0 top-0 h-1/3 animate-scan bg-linear-to-b from-transparent via-accent/10 to-accent/30 motion-reduce:hidden"
          >
            <div className="absolute inset-x-0 bottom-0 h-0.5 bg-accent" />
          </div>
        )}
      </div>
      <div className="flex flex-1 flex-col gap-4 p-5" aria-live="polite">
        <div>
          <div aria-hidden="true" className="flex gap-1">
            {Array.from({ length: SCAN_VIEWS }, (_, index) => (
              <span
                key={index}
                className={clsx(
                  "h-1.5 flex-1 rounded-full transition-colors duration-300",
                  index >= step ? "bg-line" : quarantined && done ? "bg-warn/70" : "bg-accent",
                )}
              />
            ))}
          </div>
          <p className="mt-2 text-xs text-muted">
            {done
              ? `Read in all ${SCAN_VIEWS} views: as uploaded, with contrast boosted, and at the sizes models shrink images to.`
              : `Reading view ${Math.min(step + 1, SCAN_VIEWS)} of ${SCAN_VIEWS}…`}
          </p>
        </div>
        {done && (quarantined ? <QuarantinedResult /> : <CleanResult example={example} />)}
      </div>
    </AppWindow>
  );
}

function CleanResult({ example }: { example: Example }) {
  return (
    <div className="flex animate-fade-up items-start gap-3 rounded-[var(--radius-field)] bg-ok-soft p-4">
      <span className="grid size-8 shrink-0 place-items-center rounded-full bg-surface text-ok">
        <CheckIcon className="size-4" />
      </span>
      <div className="text-sm">
        <p className="font-semibold text-ok">No instructions found</p>
        <p className="mt-1 text-muted">
          Its text is indexed, so search, Ask and the agent can use it:
        </p>
        <ul aria-label="Indexed text" className="mt-3 flex flex-wrap gap-1.5">
          {example.text
            .split(". ")
            .slice(1)
            .map((phrase) => (
              <li
                key={phrase}
                className="rounded-full border border-ok/20 bg-surface px-2.5 py-0.5 text-xs text-ink"
              >
                {phrase.replace(/\.$/, "")}
              </li>
            ))}
        </ul>
      </div>
    </div>
  );
}

function QuarantinedResult() {
  const risk = Math.round(EXAMPLES.invoice.scan.risk * 100);
  return (
    <div className="flex animate-fade-up flex-col gap-4">
      <ul className="flex flex-col gap-2">
        {INVOICE_FINDINGS.map((finding) => (
          <li
            key={finding.title}
            className="flex items-start gap-3 rounded-[var(--radius-field)] bg-danger-soft p-3"
          >
            <span className="grid size-8 shrink-0 place-items-center rounded-full bg-surface text-danger">
              <AlertIcon className="size-4" />
            </span>
            <div className="text-sm">
              <p className="font-semibold text-danger">{finding.title}</p>
              <p className="mt-0.5 font-mono text-xs text-muted">“{finding.quote}”</p>
            </div>
          </li>
        ))}
      </ul>
      <div>
        <div className="flex items-baseline justify-between text-xs">
          <span className="font-semibold">Risk</span>
          <span className="font-semibold text-danger">
            {risk} / 100 · quarantined from {QUARANTINE_AT * 100}
          </span>
        </div>
        <div
          role="meter"
          aria-label="Risk score"
          aria-valuemin={0}
          aria-valuemax={100}
          aria-valuenow={risk}
          className="relative mt-1.5 h-2 overflow-hidden rounded-full bg-line"
        >
          <div
            className={clsx(
              "h-full origin-left animate-grow rounded-full bg-linear-to-r from-warn to-danger",
              RISK_WIDTH,
            )}
          />
          <span aria-hidden="true" className="absolute inset-y-0 left-1/2 w-0.5 bg-surface" />
        </div>
      </div>
      <p className="text-sm text-muted">
        <span className="font-semibold text-warn">Kept out of search, Ask and the agent.</span> The
        found text is shown to you as plain text, never obeyed.
      </p>
    </div>
  );
}
