import { clsx } from "clsx";
import { useId, useState } from "react";

import { BotIcon, CodeIcon, LayersIcon } from "./icons";

/*
 * "Use it from your code or your agent": pick an interface on the left and the panel on the right
 * shows what it offers. Every row is real: REST routes from `api/rest/app.py`, the gRPC service
 * from `proto/sightguard/v1/image_service.proto`, and the MCP tools from `tools/registry.py`
 * (`confirm=True` tools are the ones that ask first).
 */

type Row = { label: string; detail: string; tag?: "Read-only" | "Asks first" };

const INTERFACES = [
  {
    id: "rest",
    icon: CodeIcon,
    title: "REST API",
    body: "Every feature of the app, with API keys you create and scope yourself.",
    heading: "Everything the app does, over HTTPS",
    rows: [
      { label: "Upload an image", detail: "POST /v1/assets" },
      { label: "Read its scan report", detail: "GET /v1/assets/{id}/scan" },
      { label: "Search your images", detail: "POST /v1/search" },
      { label: "Ask a question with sources", detail: "POST /v1/ask" },
      { label: "Rotate, flip, resize", detail: "POST /v1/transform" },
      { label: "Run the agent", detail: "POST /v1/agent/runs" },
    ],
    footer:
      "The OpenAPI spec is served at /openapi.json. Each key has its own rate limit and can be revoked at any time.",
  },
  {
    id: "grpc",
    icon: LayersIcon,
    title: "gRPC",
    body: "Fast image transforms for services, with the same keys and limits.",
    heading: "ImageService.Transform",
    rows: [
      { label: "Flip", detail: "horizontal or vertical" },
      { label: "Rotate", detail: "any angle, clockwise" },
      { label: "Grayscale", detail: "one channel" },
      { label: "Resize", detail: "exact width and height" },
      { label: "Thumbnail", detail: "fits a box, keeps the shape" },
    ],
    footer:
      "Steps run in order on one image. The API key is checked and every limit enforced before any pixel work.",
  },
  {
    id: "mcp",
    icon: BotIcon,
    title: "MCP server",
    body: "Six tools for any MCP-capable AI agent, with a pinned manifest.",
    heading: "Tools your agent can call",
    rows: [
      { label: "search_images", detail: "find images by their text", tag: "Read-only" },
      { label: "get_asset_info", detail: "status, format, size", tag: "Read-only" },
      { label: "get_scan_report", detail: "why it is ready or not", tag: "Read-only" },
      { label: "ask_images", detail: "answers with citations", tag: "Read-only" },
      { label: "transform_image", detail: "an edited copy", tag: "Asks first" },
      { label: "make_thumbnail", detail: "a small copy", tag: "Asks first" },
    ],
    footer:
      "The tool list is fixed and hash-checked in tests, so a new tool can't slip in unnoticed.",
  },
] as const satisfies readonly {
  id: string;
  icon: typeof CodeIcon;
  title: string;
  body: string;
  heading: string;
  rows: readonly Row[];
  footer: string;
}[];

type InterfaceId = (typeof INTERFACES)[number]["id"];

export function DeveloperHub() {
  const [active, setActive] = useState<InterfaceId>("rest");
  const panelId = useId();
  const current = INTERFACES.find((item) => item.id === active) ?? INTERFACES[0];

  return (
    <div className="grid grid-cols-[minmax(0,1fr)] gap-6 lg:grid-cols-[1fr_1.3fr]">
      <ul className="flex flex-col gap-4">
        {INTERFACES.map((item) => {
          const selected = item.id === active;
          return (
            <li key={item.id} className="flex flex-1">
              <button
                type="button"
                aria-pressed={selected}
                aria-controls={panelId}
                onClick={() => {
                  setActive(item.id);
                }}
                className={clsx(
                  "flex w-full items-center gap-4 rounded-[var(--radius-card)] border p-5 text-left transition duration-300",
                  selected
                    ? "border-accent bg-accent-soft/60 shadow-lift"
                    : "border-line bg-surface shadow-soft hover:-translate-y-0.5 hover:shadow-lift",
                )}
              >
                <span
                  className={clsx(
                    "grid size-11 shrink-0 place-items-center rounded-xl transition-colors",
                    selected ? "bg-accent text-white" : "bg-accent-soft text-accent",
                  )}
                >
                  <item.icon />
                </span>
                <span>
                  <span className="block font-semibold">{item.title}</span>
                  <span className="mt-1 block text-sm text-muted">{item.body}</span>
                </span>
              </button>
            </li>
          );
        })}
      </ul>

      <section
        id={panelId}
        aria-label={current.title}
        className="flex flex-col overflow-hidden rounded-[var(--radius-card)] bg-ink text-white shadow-float lg:min-h-[30rem]"
      >
        <div className="flex items-center gap-3 border-b border-white/10 px-5 py-3">
          <span aria-hidden="true" className="flex gap-1.5">
            <span className="size-2.5 rounded-full bg-white/20" />
            <span className="size-2.5 rounded-full bg-white/20" />
            <span className="size-2.5 rounded-full bg-white/20" />
          </span>
          <span className="text-xs font-semibold text-white/70">{current.title}</span>
        </div>
        <div key={current.id} className="flex flex-1 animate-fade-up flex-col p-6">
          <h3 className="font-mono text-sm font-semibold text-sky-300">{current.heading}</h3>
          <ul className="mt-4 flex-1 divide-y divide-white/10">
            {current.rows.map((row: Row) => (
              <li key={row.label} className="flex items-center gap-4 py-2.5">
                <span className="flex min-w-0 flex-1 flex-col gap-x-4 sm:flex-row sm:items-center sm:justify-between">
                  <span
                    className={clsx("font-semibold", current.id === "mcp" && "font-mono text-sm")}
                  >
                    {row.label}
                  </span>
                  <span
                    className={clsx(
                      "text-sm text-white/60",
                      current.id === "rest" && "font-mono text-xs",
                    )}
                  >
                    {row.detail}
                  </span>
                </span>
                {row.tag && (
                  <span
                    className={clsx(
                      "shrink-0 rounded-full border px-2 py-0.5 text-xs font-semibold",
                      row.tag === "Asks first"
                        ? "border-amber-300/30 bg-amber-300/10 text-amber-200"
                        : "border-emerald-300/30 bg-emerald-300/10 text-emerald-200",
                    )}
                  >
                    {row.tag}
                  </span>
                )}
              </li>
            ))}
          </ul>
          <p className="mt-5 rounded-xl border border-white/10 bg-white/5 p-3 text-sm text-white/70">
            {current.footer}
          </p>
        </div>
      </section>
    </div>
  );
}
