import { useState, type SyntheticEvent } from "react";
import { Link } from "react-router";

import type { AgentRun, AgentStep, PendingCall } from "@/api/client";
import {
  fetchAgentOutput,
  isActive,
  useAgentRun,
  useAgentRuns,
  useDecide,
  useStartRun,
} from "@/api/hooks";
import { PageHeader } from "@/components/AppShell";
import { saveBlob } from "@/components/BlobImage";
import { Alert, ErrorAlert } from "@/components/ui/Alert";
import { Badge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { TextArea } from "@/components/ui/Field";
import { Spinner } from "@/components/ui/Spinner";
import { formatDate } from "@/lib/format";
import { isUlid } from "@/lib/ids";

const MAX = 2000;

const TOOLS: Record<string, string> = {
  search_images: "Search your images",
  get_asset_info: "Look up an image",
  get_scan_report: "Read a scan report",
  ask_images: "Ask about your images",
  make_thumbnail: "Make a thumbnail",
  transform_image: "Transform an image",
};

const STATUS: Record<
  AgentRun["status"],
  { label: string; tone: "ok" | "warn" | "busy" | "danger" }
> = {
  running: { label: "Working", tone: "busy" },
  awaiting_approval: { label: "Needs your approval", tone: "warn" },
  done: { label: "Done", tone: "ok" },
  failed: { label: "Failed", tone: "danger" },
  expired: { label: "Expired", tone: "warn" },
};

// Why a run failed or expired, in words.
const ENDINGS: Record<string, string> = {
  approval_expired: "The approval request expired, so the run stopped.",
  server_restarted: "The server restarted while this run was in progress.",
  unavailable: "The language model is not responding.",
  internal: "Something went wrong on the server.",
};

const toolLabel = (tool: string): string => TOOLS[tool] ?? tool;

/** A value from the model, shown as text: strings as they are, anything else as JSON. */
function asText(value: unknown): string {
  return typeof value === "string" ? value : JSON.stringify(value);
}

/**
 * Give the agent a task. It works on the server as you, and stops to ask before anything that
 * costs work or makes a file. Everything it says is untrusted model output: text only.
 */
export function Agent() {
  const runs = useAgentRuns();
  const start = useStartRun();
  const [task, setTask] = useState("");
  const [chosen, setChosen] = useState<string | null>(null);
  const latest = runs.data?.items[0]?.id ?? null;
  const runId = chosen ?? latest;
  const run = useAgentRun(runId);
  const busy = run.data !== undefined && isActive(run.data);

  function submit(event: SyntheticEvent) {
    event.preventDefault();
    const t = task.trim();
    if (!t) return;
    start.mutate(t, {
      onSuccess: (started) => {
        setChosen(started.id);
        setTask("");
      },
    });
  }

  return (
    <>
      <PageHeader
        title="Agent"
        description="Describe a task. The agent searches and reads your images as you, and asks before it makes anything."
      />
      {runs.isPending && <Spinner label="Loading" />}
      {runs.isError && <ErrorAlert error={runs.error} title="Couldn't load the agent" />}
      {runs.data && !runs.data.enabled && (
        <Alert tone="warn" title="The agent isn't available right now">
          This server has no language model configured.
        </Alert>
      )}
      {runs.data?.enabled && (
        <form onSubmit={submit} className="flex flex-col gap-3">
          <TextArea
            label="Task"
            placeholder="e.g. Find my March invoice and make a thumbnail of it"
            maxLength={MAX}
            hint={`${String(task.length)}/${String(MAX)}`}
            value={task}
            onChange={(e) => {
              setTask(e.target.value);
            }}
          />
          <div className="flex items-center gap-3">
            <Button type="submit" busy={start.isPending} disabled={!task.trim() || busy}>
              Start
            </Button>
            {busy && <span className="text-xs text-subtle">One task at a time.</span>}
          </div>
          {start.isError && <ErrorAlert error={start.error} title="Couldn't start" />}
        </form>
      )}
      <div className="mt-6">
        {run.isError && <ErrorAlert error={run.error} title="Couldn't load the run" />}
        {run.data && <RunCard run={run.data} />}
      </div>
    </>
  );
}

function RunCard({ run }: { run: AgentRun }) {
  const status = STATUS[run.status];
  const ending = run.stop_reason ? ENDINGS[run.stop_reason] : undefined;
  return (
    <Card className="flex flex-col gap-4 p-5" aria-label="Agent run">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <Badge tone={status.tone}>{status.label}</Badge>
        <span className="text-xs text-subtle">Started {formatDate(run.created_at, true)}</span>
      </div>
      {run.steps.length > 0 && <Steps steps={run.steps} />}
      {run.status === "running" && <Spinner size="sm" label="The agent is working" />}
      {run.pending && <Approval runId={run.id} pending={run.pending} />}
      {run.status === "done" && run.stop_reason !== "answered" && run.stop_reason && (
        <Alert tone="warn">The agent stopped early ({run.stop_reason}).</Alert>
      )}
      {(run.status === "failed" || run.status === "expired") && (
        <Alert tone={run.status === "failed" ? "error" : "warn"}>
          {ending ?? `The run ended (${run.stop_reason ?? "unknown"}).`}
        </Alert>
      )}
      {run.answer !== null && <AnswerBlock run={run} />}
      {run.outputs.length > 0 && <Outputs run={run} />}
      {!isActive(run) && run.answer === null && run.status === "done" && (
        <p className="text-xs text-subtle">This run's details have expired.</p>
      )}
    </Card>
  );
}

function Steps({ steps }: { steps: AgentStep[] }) {
  return (
    <section aria-label="Steps">
      <h2 className="mb-2 text-sm font-semibold">Steps</h2>
      <ol className="flex list-decimal flex-col gap-1 pl-5 text-sm">
        {steps.map((step, i) => (
          // Steps only grow, so the index is stable.
          <li key={i}>
            {toolLabel(step.tool)}
            {step.asset_id && isUlid(step.asset_id) && (
              <>
                {" "}
                <Link
                  to={`/assets/${step.asset_id}`}
                  className="font-mono text-accent hover:underline"
                >
                  {step.asset_id.slice(-6)}
                </Link>
              </>
            )}
            {": "}
            <span className={step.outcome === "ok" ? "text-ok" : "text-warn"}>{step.outcome}</span>
          </li>
        ))}
      </ol>
    </section>
  );
}

function Approval({ runId, pending }: { runId: string; pending: PendingCall }) {
  const decide = useDecide();
  // One click per card: the server also refuses a second use of the same call_id.
  const answered = decide.isPending || decide.variables?.callId === pending.call_id;
  const choose = (approve: boolean) => {
    decide.mutate({ run: runId, callId: pending.call_id, approve });
  };
  return (
    <section
      aria-label="Approval needed"
      className="rounded-[var(--radius-field)] border border-warn/40 bg-warn-soft p-4"
    >
      <h2 className="text-sm font-semibold">Allow this action?</h2>
      <p className="mt-1 text-sm">{toolLabel(pending.tool)}</p>
      {/* Arguments come from the model: shown as text, exactly what will run. */}
      <dl className="mt-3 grid grid-cols-[max-content_1fr] gap-x-4 gap-y-1 text-sm">
        {Object.entries(pending.arguments).map(([name, value]) => (
          <div key={name} className="contents">
            <dt className="text-subtle">{name}</dt>
            <dd className="break-all font-mono">{asText(value)}</dd>
          </div>
        ))}
      </dl>
      <p className="mt-2 text-xs text-subtle">
        Expires {formatDate(pending.expires_at, true)}. If it expires, the run stops.
      </p>
      <div className="mt-3 flex gap-2">
        <Button
          busy={decide.isPending && decide.variables.approve}
          disabled={answered}
          onClick={() => {
            choose(true);
          }}
        >
          Approve
        </Button>
        <Button
          variant="secondary"
          busy={decide.isPending && !decide.variables.approve}
          disabled={answered}
          onClick={() => {
            choose(false);
          }}
        >
          Deny
        </Button>
      </div>
      {decide.isError && <ErrorAlert error={decide.error} title="Couldn't send your answer" />}
    </section>
  );
}

function AnswerBlock({ run }: { run: AgentRun }) {
  const cited = run.citations.filter((id) => isUlid(id));
  return (
    <section aria-label="Answer">
      <h2 className="mb-2 text-sm font-semibold">Answer</h2>
      {/* Model output is untrusted: plain text only, never markup. */}
      <p className="whitespace-pre-wrap text-sm leading-relaxed">{run.answer}</p>
      {cited.length > 0 && (
        <p className="mt-3 border-t border-line pt-3 text-xs text-subtle">
          {"Sources: "}
          {cited.map((id, i) => (
            <span key={id}>
              {i > 0 && ", "}
              <Link to={`/assets/${id}`} className="font-mono text-accent hover:underline">
                {id.slice(-6)}
              </Link>
            </span>
          ))}
        </p>
      )}
    </section>
  );
}

function Outputs({ run }: { run: AgentRun }) {
  const [error, setError] = useState<unknown>(null);
  async function download(n: number) {
    setError(null);
    try {
      saveBlob(await fetchAgentOutput(run.id, n), `agent-output-${String(n)}.png`);
    } catch (err) {
      setError(err);
    }
  }
  return (
    <section aria-label="Images made">
      <h2 className="mb-2 text-sm font-semibold">Images made</h2>
      <ul className="flex flex-col gap-2 text-sm">
        {run.outputs.map((out) => (
          <li key={out.n} className="flex flex-wrap items-center gap-3">
            <span>
              {toolLabel(out.tool)} ({out.width}×{out.height})
            </span>
            <Button
              size="sm"
              variant="secondary"
              onClick={() => {
                void download(out.n);
              }}
            >
              Download image {out.n}
            </Button>
          </li>
        ))}
      </ul>
      {error !== null && <ErrorAlert error={error} title="Couldn't download" />}
      <p className="mt-2 text-xs text-subtle">Kept for 15 minutes after the run ends.</p>
    </section>
  );
}
