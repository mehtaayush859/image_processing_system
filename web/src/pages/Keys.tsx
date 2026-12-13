import { clsx } from "clsx";
import { useState, type SyntheticEvent } from "react";

import type { ApiKey, CreatedKey, KeyScope } from "@/api/client";
import { useApiKeys, useCreateKey, useRevokeKey } from "@/api/hooks";
import { PageHeader } from "@/components/AppShell";
import { Alert, ErrorAlert } from "@/components/ui/Alert";
import { Badge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { Dialog } from "@/components/ui/Dialog";
import { EmptyState } from "@/components/ui/EmptyState";
import { Input } from "@/components/ui/Field";
import { Spinner } from "@/components/ui/Spinner";
import { formatDate } from "@/lib/format";

export const SCOPES: { id: KeyScope; label: string }[] = [
  { id: "assets:read", label: "Read images" },
  { id: "assets:write", label: "Upload and delete images" },
  { id: "search", label: "Search" },
  { id: "ask", label: "Ask" },
  { id: "transform", label: "Transform" },
];
const EXPIRY = [
  { days: 30, label: "30 days" },
  { days: 90, label: "90 days" },
  { days: 365, label: "1 year" },
  { days: null, label: "Never" },
] as const;
const NAME = /^[A-Za-z0-9 _.-]{1,40}$/;

function keyState(key: ApiKey): { label: string; tone: "ok" | "neutral" | "danger" } {
  if (key.revoked_at) return { label: "Revoked", tone: "neutral" };
  if (key.expires_at && new Date(key.expires_at) <= new Date()) {
    return { label: "Expired", tone: "danger" };
  }
  return { label: "Active", tone: "ok" };
}

function CreateKeyForm({ onCreated }: { onCreated: (key: CreatedKey) => void }) {
  const create = useCreateKey();
  const [name, setName] = useState("");
  const [scopes, setScopes] = useState<KeyScope[]>(["assets:read", "search"]);
  const [days, setDays] = useState<number | null>(90);
  const [touched, setTouched] = useState(false);
  const nameError =
    touched && !NAME.test(name.trim()) ? "1–40 letters, digits, space, _ . -" : null;

  function submit(event: SyntheticEvent) {
    event.preventDefault();
    setTouched(true);
    if (!NAME.test(name.trim()) || scopes.length === 0) return;
    create.mutate(
      { name: name.trim(), scopes, expires_in_days: days },
      {
        onSuccess: (key) => {
          setName("");
          setTouched(false);
          onCreated(key);
        },
      },
    );
  }

  return (
    <Card className="p-5">
      <h2 className="font-semibold">New key</h2>
      <form noValidate onSubmit={submit} className="mt-4 flex flex-col gap-4">
        <Input
          label="Name"
          placeholder="e.g. laptop CLI"
          maxLength={40}
          value={name}
          error={nameError}
          onChange={(e) => {
            setName(e.target.value);
          }}
          onBlur={() => {
            setTouched(true);
          }}
        />
        <fieldset>
          <legend className="text-sm font-medium">Permissions</legend>
          <div className="mt-2 grid gap-2 sm:grid-cols-2">
            {SCOPES.map((s) => (
              <label key={s.id} className="flex items-center gap-2 text-sm">
                <input
                  type="checkbox"
                  className="size-4 accent-[var(--color-accent)]"
                  checked={scopes.includes(s.id)}
                  onChange={(e) => {
                    setScopes((cur) =>
                      e.target.checked ? [...cur, s.id] : cur.filter((x) => x !== s.id),
                    );
                  }}
                />
                {s.label}
              </label>
            ))}
          </div>
          {scopes.length === 0 && (
            <p className="mt-1 text-xs text-danger">Choose at least one permission.</p>
          )}
        </fieldset>
        <fieldset>
          <legend className="text-sm font-medium">Expires</legend>
          <div className="mt-2 flex flex-wrap gap-2">
            {EXPIRY.map((e) => (
              <button
                key={e.label}
                type="button"
                aria-pressed={days === e.days}
                onClick={() => {
                  setDays(e.days);
                }}
                className={clsx(
                  "rounded-full border px-3 py-1 text-sm",
                  days === e.days ? "border-ink bg-ink text-white" : "border-line bg-surface",
                )}
              >
                {e.label}
              </button>
            ))}
          </div>
        </fieldset>
        {create.isError && <ErrorAlert error={create.error} />}
        <div>
          <Button type="submit" busy={create.isPending} disabled={scopes.length === 0}>
            Create key
          </Button>
        </div>
      </form>
    </Card>
  );
}

function ShowOnce({ created, onClose }: { created: CreatedKey | null; onClose: () => void }) {
  const [copied, setCopied] = useState(false);
  return (
    <Dialog
      open={created !== null}
      title="Copy your new key"
      onClose={() => {
        setCopied(false);
        onClose();
      }}
    >
      <p className="text-sm text-muted">
        This is the only time it's shown. Store it in a password manager or an environment variable;
        never in code or in the browser.
      </p>
      <pre className="mt-4 overflow-x-auto rounded-xl bg-canvas p-3 font-mono text-xs">
        {created?.key}
      </pre>
      <div className="mt-6 flex justify-end gap-2">
        <Button
          variant="secondary"
          onClick={() => {
            if (created) {
              void navigator.clipboard.writeText(created.key).then(() => {
                setCopied(true);
              });
            }
          }}
        >
          {copied ? "Copied" : "Copy"}
        </Button>
        <Button
          onClick={() => {
            setCopied(false);
            onClose();
          }}
        >
          Done
        </Button>
      </div>
    </Dialog>
  );
}

export function Keys() {
  const list = useApiKeys();
  const revoke = useRevokeKey();
  const [created, setCreated] = useState<CreatedKey | null>(null);
  const [revoking, setRevoking] = useState<ApiKey | null>(null);

  return (
    <>
      <PageHeader
        title="API keys"
        description="For scripts, the CLI and the MCP server. The browser itself never uses a key."
      />
      <div className="grid gap-6 lg:grid-cols-[3fr_2fr]">
        <Card>
          {list.isPending ? (
            <div className="flex justify-center p-8">
              <Spinner label="Loading keys…" />
            </div>
          ) : list.isError ? (
            <div className="p-5">
              <ErrorAlert error={list.error} />
            </div>
          ) : list.data.length === 0 ? (
            <EmptyState title="No keys yet">Create one to use SightGuard from a script.</EmptyState>
          ) : (
            <ul className="divide-y divide-line">
              {list.data.map((key) => {
                const state = keyState(key);
                return (
                  <li key={key.id} className="flex flex-wrap items-center gap-3 p-4">
                    <div className="min-w-0 flex-1">
                      <p className="flex items-center gap-2 text-sm font-semibold">
                        {key.name ?? "Unnamed key"} <Badge tone={state.tone}>{state.label}</Badge>
                      </p>
                      <p className="mt-1 text-xs text-subtle">
                        <code className="font-mono">sg_{key.id}_…</code> · {key.scopes.join(", ")} ·
                        created {formatDate(key.created_at)}
                        {key.expires_at && ` · expires ${formatDate(key.expires_at)}`}
                      </p>
                    </div>
                    {state.label === "Active" && (
                      <Button
                        variant="ghost"
                        size="sm"
                        onClick={() => {
                          setRevoking(key);
                        }}
                      >
                        Revoke
                      </Button>
                    )}
                  </li>
                );
              })}
            </ul>
          )}
        </Card>
        <div className="flex flex-col gap-4">
          <CreateKeyForm onCreated={setCreated} />
          <Alert tone="info">
            Use a key with <code className="font-mono">Authorization: Bearer sg_…</code>.
          </Alert>
        </div>
      </div>
      <ShowOnce
        created={created}
        onClose={() => {
          setCreated(null);
        }}
      />
      <Dialog
        open={revoking !== null}
        title="Revoke this key?"
        onClose={() => {
          setRevoking(null);
          revoke.reset();
        }}
      >
        <p className="text-sm text-muted">
          Anything using <span className="font-semibold text-ink">{revoking?.name ?? "it"}</span>{" "}
          stops working immediately.
        </p>
        {revoke.isError && (
          <div className="mt-3">
            <ErrorAlert error={revoke.error} />
          </div>
        )}
        <div className="mt-6 flex justify-end gap-2">
          <Button
            variant="secondary"
            onClick={() => {
              setRevoking(null);
            }}
          >
            Cancel
          </Button>
          <Button
            variant="danger"
            busy={revoke.isPending}
            onClick={() => {
              if (revoking)
                revoke.mutate(revoking.id, {
                  onSuccess: () => {
                    setRevoking(null);
                  },
                });
            }}
          >
            Revoke key
          </Button>
        </div>
      </Dialog>
    </>
  );
}
