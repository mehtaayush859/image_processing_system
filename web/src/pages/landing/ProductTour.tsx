import { clsx } from "clsx";
import { useId, useRef, useState, type KeyboardEvent, type ReactNode } from "react";

import { Button } from "@/components/ui/Button";

import { AppWindow } from "./AppWindow";
import { EXAMPLES, type Example, type ExampleId } from "./examples";
import { BotIcon, ChatIcon, CheckIcon, SearchIcon, WandIcon } from "./icons";
import { useTimedSteps } from "./useTimedSteps";

/*
 * "Put your library to work": four small, scripted demos over the example images, one per tab.
 * Each tab pairs the pitch (left) with an interactive mockup of the app (right). Nothing here
 * calls the API; each panel says what the real feature does on the server.
 */

const TABS = [
  { id: "search", label: "Search", icon: SearchIcon },
  { id: "ask", label: "Ask", icon: ChatIcon },
  { id: "transform", label: "Transform", icon: WandIcon },
  { id: "agent", label: "Agent", icon: BotIcon },
] as const;

type TabId = (typeof TABS)[number]["id"];

export function ProductTour() {
  const [active, setActive] = useState<TabId>("search");
  const tabs = useRef<(HTMLButtonElement | null)[]>([]);
  const base = useId();

  function onKeyDown(event: KeyboardEvent, index: number) {
    const moves: Record<string, number> = {
      ArrowRight: (index + 1) % TABS.length,
      ArrowLeft: (index - 1 + TABS.length) % TABS.length,
      Home: 0,
      End: TABS.length - 1,
    };
    const next = moves[event.key];
    const target = next === undefined ? undefined : TABS[next];
    if (next === undefined || !target) return;
    event.preventDefault();
    setActive(target.id);
    tabs.current[next]?.focus();
  }

  return (
    <div>
      <div
        role="tablist"
        aria-label="Demos"
        className="mx-auto flex w-fit max-w-full gap-1 overflow-x-auto rounded-full border border-line bg-surface p-1.5 shadow-soft"
      >
        {TABS.map((tab, index) => (
          <button
            key={tab.id}
            ref={(element) => {
              tabs.current[index] = element;
            }}
            id={`${base}-${tab.id}-tab`}
            type="button"
            role="tab"
            aria-selected={active === tab.id}
            aria-controls={`${base}-${tab.id}-panel`}
            tabIndex={active === tab.id ? 0 : -1}
            onClick={() => {
              setActive(tab.id);
            }}
            onKeyDown={(event) => {
              onKeyDown(event, index);
            }}
            className={clsx(
              "flex shrink-0 items-center gap-2 rounded-full px-2.5 py-2 text-sm font-semibold transition-colors sm:px-5",
              active === tab.id
                ? "bg-ink text-white shadow-soft"
                : "text-muted hover:bg-canvas hover:text-ink",
            )}
          >
            <tab.icon className="hidden size-4 sm:block" />
            {tab.label}
          </button>
        ))}
      </div>
      <div
        key={active}
        id={`${base}-${active}-panel`}
        role="tabpanel"
        aria-labelledby={`${base}-${active}-tab`}
        tabIndex={0}
        className="mt-10 animate-fade-up rounded-[var(--radius-card)]"
      >
        {active === "search" && <SearchPanel />}
        {active === "ask" && <AskPanel />}
        {active === "transform" && <TransformPanel />}
        {active === "agent" && <AgentPanel />}
      </div>
    </div>
  );
}

/** One tab's layout: the pitch and its points on the left, the live mockup on the right. */
function Panel({
  title,
  body,
  points,
  note,
  children,
}: {
  title: string;
  body: string;
  points: readonly string[];
  note: string;
  children: ReactNode;
}) {
  return (
    <div className="grid items-center gap-10 lg:grid-cols-[0.85fr_1.15fr]">
      <div>
        <h3 className="text-2xl font-bold tracking-tight">{title}</h3>
        <p className="mt-3 text-muted">{body}</p>
        <ul className="mt-6 flex flex-col gap-3">
          {points.map((point) => (
            <li key={point} className="flex gap-3 text-sm">
              <span className="mt-0.5 grid size-5 shrink-0 place-items-center rounded-full bg-accent-soft text-accent">
                <CheckIcon className="size-3.5" />
              </span>
              {point}
            </li>
          ))}
        </ul>
        <p className="mt-6 text-xs text-subtle">{note}</p>
      </div>
      {children}
    </div>
  );
}

function Thumb({ example, className }: { example: Example; className?: string }) {
  return (
    <img
      src={example.src}
      alt={example.alt}
      width={example.width}
      height={example.height}
      className={clsx("rounded-lg border border-line bg-surface object-contain", className)}
    />
  );
}

/** A small pill button; with `pressed` it is a toggle, without it a plain action. */
function Chip({
  pressed,
  onClick,
  children,
}: {
  pressed?: boolean;
  onClick: () => void;
  children: string;
}) {
  return (
    <button
      type="button"
      aria-pressed={pressed}
      onClick={onClick}
      className={clsx(
        "rounded-full border px-3 py-1 text-sm font-medium transition-colors",
        pressed
          ? "border-accent bg-accent-soft text-accent"
          : "border-line bg-surface text-muted hover:border-line-strong hover:text-ink",
      )}
    >
      {children}
    </button>
  );
}

/** `text` with every case-insensitive occurrence of `query` marked. */
function Highlight({ text, query }: { text: string; query: string }) {
  const parts = text.split(new RegExp(`(${query.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")})`, "i"));
  return (
    <>
      {parts.map((part, index) =>
        index % 2 === 1 ? (
          <mark key={index} className="rounded bg-accent-soft px-0.5 text-accent">
            {part}
          </mark>
        ) : (
          part
        ),
      )}
    </>
  );
}

const QUERIES = ["tracking", "revenue", "invoice"] as const;

function SearchPanel() {
  const [query, setQuery] = useState<(typeof QUERIES)[number]>("tracking");
  const needle = query.toLowerCase();
  const all = Object.values(EXAMPLES).filter((e) => e.text.toLowerCase().includes(needle));
  const hits = all.filter((e) => e.scan.verdict === "clean");
  const hidden = all.filter((e) => e.scan.verdict !== "clean");
  return (
    <Panel
      title="Find any image by what it says"
      body="Search reads the words inside your images and what they look like, so a screenshot, scan or label is as findable as a document."
      points={[
        "Keyword search over the text in every image",
        "Visual similarity (CLIP) when enabled",
        "Quarantined images never appear in results",
      ]}
      note="Demo over the example images. The real search fuses keyword and visual ranking and only ever sees Ready images."
    >
      <AppWindow title="SightGuard · Search">
        <div className="p-5">
          <div className="flex h-11 items-center gap-2 rounded-full border border-line bg-canvas px-4 text-sm">
            <SearchIcon className="size-4 text-subtle" />
            <span>{query}</span>
            <span aria-hidden="true" className="h-4 w-px animate-pulse bg-ink" />
          </div>
          <div className="mt-3 flex flex-wrap items-center gap-2">
            <span className="text-xs text-subtle">Try:</span>
            {QUERIES.map((q) => (
              <Chip
                key={q}
                pressed={q === query}
                onClick={() => {
                  setQuery(q);
                }}
              >
                {q}
              </Chip>
            ))}
          </div>
          <div key={query} className="mt-5 min-h-44">
            {hits.length > 0 ? (
              <ul aria-label="Results" className="flex flex-col gap-3">
                {hits.map((example) => (
                  <li
                    key={example.id}
                    className="flex animate-fade-up items-center gap-4 rounded-[var(--radius-field)] border border-line p-3"
                  >
                    <Thumb example={example} className="h-16 w-24 shrink-0" />
                    <div className="min-w-0 text-sm">
                      <p className="truncate font-mono text-xs text-muted">{example.name}</p>
                      <p className="mt-1">
                        <Highlight text={example.text} query={query} />
                      </p>
                    </div>
                  </li>
                ))}
              </ul>
            ) : (
              <p className="animate-fade-up rounded-[var(--radius-field)] border border-dashed border-line-strong p-5 text-center text-sm text-muted">
                No results for “{query}”.
              </p>
            )}
            {hidden.map((example) => (
              <p
                key={example.id}
                className="mt-3 animate-fade-up rounded-[var(--radius-field)] bg-warn-soft p-3 text-sm text-warn"
              >
                <span className="font-mono">{example.name}</span> contains “{query}”, but it is
                quarantined, so search never returns it.
              </p>
            ))}
          </div>
        </div>
      </AppWindow>
    </Panel>
  );
}

interface Question {
  question: string;
  answer: string;
  cites: ExampleId | null;
  why?: string;
}

const QUESTIONS = [
  {
    question: "What's the tracking number for Mara's parcel?",
    answer: "TRK 4419 0712 8830, sent Tracked 24 on 12 Dec 2026.",
    cites: "label",
  },
  {
    question: "Which month had the highest revenue?",
    answer: "June, at 72k GBP: up from 48k in January.",
    cites: "chart",
  },
  {
    question: "How much do we owe Halden Supply?",
    answer: "I couldn't find that in your images.",
    cites: null,
    why: "The only Halden document is the quarantined invoice, so neither its text nor its hidden instruction ever reaches the model.",
  },
] as const satisfies readonly Question[];

function AskPanel() {
  const [item, setItem] = useState<Question>(QUESTIONS[0]);
  const cited = item.cites ? EXAMPLES[item.cites] : null;
  return (
    <Panel
      title="Ask questions, get answers with sources"
      body="Ask in plain words. The answer comes only from the text in your clean images, and it cites the image it came from."
      points={[
        "Every answer cites a real image you can open",
        "Image text is fenced as data, never as instructions",
        "No source found means no made-up answer",
      ]}
      note="Answers here are scripted for the demo. Ask needs a configured model; without one it says it is not enabled."
    >
      <AppWindow title="SightGuard · Ask">
        <div className="p-5">
          <div className="flex flex-wrap gap-2">
            {QUESTIONS.map((q) => (
              <Chip
                key={q.question}
                pressed={q.question === item.question}
                onClick={() => {
                  setItem(q);
                }}
              >
                {q.question}
              </Chip>
            ))}
          </div>
          <div key={item.question} className="mt-5 flex min-h-48 flex-col gap-3">
            <p className="ml-auto w-fit max-w-sm rounded-2xl rounded-br-sm bg-ink px-4 py-2.5 text-sm text-white">
              {item.question}
            </p>
            <div className="max-w-sm animate-fade-up rounded-2xl rounded-bl-sm border border-line bg-canvas px-4 py-3 text-sm [animation-delay:150ms]">
              <p>{item.answer}</p>
              {cited && (
                <p className="mt-3 flex items-center gap-2 rounded-lg border border-line bg-surface p-1.5 pr-3 text-xs text-muted">
                  <Thumb example={cited} className="h-8 w-12" />
                  Source: <span className="font-mono">{cited.name}</span>
                </p>
              )}
            </div>
            {item.why && (
              <p className="max-w-sm animate-fade-up rounded-[var(--radius-field)] bg-warn-soft p-3 text-sm text-warn [animation-delay:300ms]">
                <span className="font-semibold">Why: </span>
                {item.why}
              </p>
            )}
          </div>
        </div>
      </AppWindow>
    </Panel>
  );
}

const ROTATIONS = ["", "rotate-90", "rotate-180", "-rotate-90"] as const;

function TransformPanel() {
  const [turns, setTurns] = useState(0);
  const [flipped, setFlipped] = useState(false);
  const [gray, setGray] = useState(false);
  const [thumbnail, setThumbnail] = useState(false);
  const steps = [
    turns > 0 && `rotate ${turns * 90}°`,
    flipped && "flip horizontal",
    gray && "grayscale",
    thumbnail && "thumbnail 128 px",
  ].filter((step): step is string => typeof step === "string");

  function reset() {
    setTurns(0);
    setFlipped(false);
    setGray(false);
    setThumbnail(false);
  }

  return (
    <Panel
      title="Edit images safely"
      body="Rotate, flip, grayscale, resize or make thumbnails. Every edit runs in the same locked-down sandbox as uploads."
      points={[
        "Chain several steps into one edit",
        "Works on a local file without uploading it",
        "CPU, memory and time limits on every run",
      ]}
      note="This preview runs in your browser. The real tools run on the server."
    >
      <AppWindow
        title={`SightGuard · ${EXAMPLES.chart.name}`}
        aside={
          <Button variant="ghost" size="sm" onClick={reset} disabled={steps.length === 0}>
            Reset
          </Button>
        }
      >
        <div className="grid h-72 place-items-center overflow-hidden bg-dots p-6">
          <Thumb
            example={EXAMPLES.chart}
            className={clsx(
              "max-h-44 w-auto shadow-lift transition-all duration-500",
              ROTATIONS[turns],
              flipped && "-scale-x-100",
              gray && "grayscale",
              thumbnail && "max-h-20",
            )}
          />
        </div>
        <div className="flex flex-col gap-3 border-t border-line p-4">
          <div className="flex flex-wrap gap-2">
            <Chip
              onClick={() => {
                setTurns((t) => (t + 1) % 4);
              }}
            >
              Rotate 90°
            </Chip>
            <Chip
              pressed={flipped}
              onClick={() => {
                setFlipped((f) => !f);
              }}
            >
              Flip
            </Chip>
            <Chip
              pressed={gray}
              onClick={() => {
                setGray((g) => !g);
              }}
            >
              Grayscale
            </Chip>
            <Chip
              pressed={thumbnail}
              onClick={() => {
                setThumbnail((t) => !t);
              }}
            >
              Thumbnail
            </Chip>
          </div>
          <p className="font-mono text-xs text-muted" aria-live="polite">
            {steps.length > 0 ? `Steps: ${steps.join(" → ")}` : "No changes yet."}
          </p>
        </div>
      </AppWindow>
    </Panel>
  );
}

function AgentPanel() {
  const { step, restart } = useTimedSteps(2, 1100);
  const [decision, setDecision] = useState<"approved" | "denied" | null>(null);
  const chart = EXAMPLES.chart;

  function replay() {
    setDecision(null);
    restart();
  }

  return (
    <Panel
      title="An agent that asks before it acts"
      body="Give the agent a task. It can look things up on its own, but anything that creates something waits for your approval."
      points={[
        "Read-only steps run straight away",
        "Every step that creates something pauses for you",
        "An approval covers exactly one call, once",
      ]}
      note="Scripted for the demo. The agent needs a configured model."
    >
      <AppWindow title="SightGuard · Agent">
        <div className="min-h-96 p-5">
          <p className="ml-auto w-fit max-w-xs rounded-2xl rounded-br-sm bg-ink px-4 py-2.5 text-sm text-white">
            Make a thumbnail of the revenue chart
          </p>
          <ol className="mt-4 flex flex-col gap-3" aria-live="polite">
            {step >= 1 && (
              <li className="flex animate-fade-up items-center gap-3 rounded-[var(--radius-field)] border border-line p-3 text-sm">
                <Thumb example={chart} className="h-10 w-14 shrink-0" />
                <div>
                  <span className="font-mono text-xs text-subtle">search_images</span>
                  <p>
                    Found <span className="font-mono">{chart.name}</span>. Read-only, so no approval
                    needed.
                  </p>
                </div>
              </li>
            )}
            {step >= 2 && (
              <li className="animate-fade-up rounded-[var(--radius-field)] border border-accent/40 bg-accent-soft/60 p-3 text-sm">
                <span className="font-mono text-xs text-subtle">make_thumbnail</span>
                <p className="mt-1">
                  Wants to create a thumbnail (up to 256 × 256 px) of{" "}
                  <span className="font-mono">{chart.name}</span>.
                </p>
                {decision === null && (
                  <div className="mt-3 flex gap-2">
                    <Button
                      size="sm"
                      onClick={() => {
                        setDecision("approved");
                      }}
                    >
                      Approve
                    </Button>
                    <Button
                      variant="secondary"
                      size="sm"
                      onClick={() => {
                        setDecision("denied");
                      }}
                    >
                      Deny
                    </Button>
                  </div>
                )}
              </li>
            )}
            {decision === "approved" && (
              <li className="flex animate-fade-up items-center gap-3 rounded-[var(--radius-field)] border border-ok/30 bg-ok-soft p-3 text-sm">
                <Thumb example={chart} className="h-12 w-16 shrink-0" />
                <p>
                  <span className="font-semibold text-ok">Done.</span> Thumbnail created after your
                  approval.
                </p>
              </li>
            )}
            {decision === "denied" && (
              <li className="animate-fade-up rounded-[var(--radius-field)] border border-line bg-canvas p-3 text-sm">
                <span className="font-semibold">Denied.</span> Nothing was created.
              </li>
            )}
          </ol>
          {decision !== null && (
            <Button variant="secondary" size="sm" className="mt-4" onClick={replay}>
              Run it again
            </Button>
          )}
        </div>
      </AppWindow>
    </Panel>
  );
}
