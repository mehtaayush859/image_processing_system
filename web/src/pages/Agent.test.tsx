import { screen, within } from "@testing-library/react";
import { vi } from "vitest";

import type { AgentRun } from "@/api/client";
import { renderApp } from "@/test/render";
import { apiError, json, ME, mockApi } from "@/test/server";

const RUN = "01JF00000000000000000RUN01";
const IMAGE = "01JF0000000000000000000ABC";

function run(overrides: Partial<AgentRun> = {}): AgentRun {
  return {
    id: RUN,
    status: "running",
    stop_reason: null,
    created_at: "2026-12-13T10:00:00Z",
    steps: [],
    pending: null,
    answer: null,
    citations: [],
    outputs: [],
    ...overrides,
  };
}

const waiting = run({
  status: "awaiting_approval",
  pending: {
    call_id: "call-1",
    tool: "make_thumbnail",
    arguments: { asset_id: IMAGE, max_width: 64, note: "<img src=x onerror=alert(1)>" },
    asset_id: IMAGE,
    expires_at: "2026-12-13T10:10:00Z",
  },
});

const list = (...items: AgentRun[]) => json({ enabled: true, items });

it.each([
  ["no model configured", json({ enabled: false, items: [] })],
  ["no agent routes on this server", apiError(404, "not_found", "not found")],
])("says when the agent is off: %s", async (_, reply) => {
  mockApi({ "GET /v1/me": json(ME), "GET /v1/agent/runs": reply });
  renderApp("/agent");
  expect(await screen.findByText("The agent isn't available right now")).toBeInTheDocument();
  expect(screen.queryByLabelText("Task")).not.toBeInTheDocument();
});

it("starts a task and shows the answer as text, linking only real citations", async () => {
  const answer = "Found it [x]. <a href='https://evil.example'>click</a>";
  let polls = 0;
  const server = mockApi({
    "GET /v1/me": json(ME),
    "GET /v1/agent/runs": list(),
    "POST /v1/agent/runs": json(run(), 202),
    [`GET /v1/agent/runs/${RUN}`]: () => {
      polls += 1;
      return json(
        run({
          status: "done",
          stop_reason: "answered",
          steps: [{ tool: "search_images", outcome: "ok", asset_id: null }],
          answer,
          citations: [IMAGE, "javascript:alert(1)"],
        }),
      );
    },
  });
  const { user, container } = renderApp("/agent");
  await user.type(await screen.findByLabelText("Task"), "  find my invoice ");
  await user.click(screen.getByRole("button", { name: "Start" }));
  expect(await screen.findByText(answer, {}, { timeout: 3000 })).toBeInTheDocument();
  expect(polls).toBeGreaterThan(0);
  expect(server.find("POST /v1/agent/runs")[0]?.body).toEqual({ task: "find my invoice" });
  const steps = screen.getByRole("region", { name: "Steps" });
  expect(within(steps).getByRole("listitem")).toHaveTextContent("Search your images: ok");
  const links = Array.from(container.querySelectorAll("main a")).map((a) => a.getAttribute("href"));
  expect(links).toEqual([`/assets/${IMAGE}`]);
});

it("shows the pending call as text and sends one decision", async () => {
  const server = mockApi({
    "GET /v1/me": json(ME),
    "GET /v1/agent/runs": list(waiting),
    [`GET /v1/agent/runs/${RUN}`]: json(waiting),
    [`POST /v1/agent/runs/${RUN}/approve`]: json(run(), 202),
  });
  const { user, container } = renderApp("/agent");
  const card = await screen.findByRole("region", { name: "Approval needed" });
  expect(within(card).getByText("Make a thumbnail")).toBeInTheDocument();
  expect(within(card).getByText("<img src=x onerror=alert(1)>")).toBeInTheDocument();
  expect(container.querySelector("main img")).toBeNull(); // markup stayed text
  expect(within(card).getByText("64")).toBeInTheDocument();
  await user.click(within(card).getByRole("button", { name: "Approve" }));
  expect(server.find(`POST /v1/agent/runs/${RUN}/approve`).map((c) => c.body)).toEqual([
    { call_id: "call-1" },
  ]);
  expect(server.find(`POST /v1/agent/runs/${RUN}/approve`)[0]?.headers.get("x-csrf-token")).toBe(
    ME.csrf_token,
  );
  expect(screen.getByLabelText("Task")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Start" })).toBeDisabled(); // one task at a time
});

it("refuses a second click on the same card", async () => {
  mockApi({
    "GET /v1/me": json(ME),
    "GET /v1/agent/runs": list(waiting),
    [`GET /v1/agent/runs/${RUN}`]: json(waiting),
    [`POST /v1/agent/runs/${RUN}/deny`]: apiError(409, "conflict", "no longer valid"),
  });
  const { user } = renderApp("/agent");
  const card = await screen.findByRole("region", { name: "Approval needed" });
  await user.click(within(card).getByRole("button", { name: "Deny" }));
  expect(await within(card).findByRole("alert")).toBeInTheDocument();
  expect(within(card).getByRole("button", { name: "Approve" })).toBeDisabled();
  expect(within(card).getByRole("button", { name: "Deny" })).toBeDisabled();
});

it("downloads the images a run made", async () => {
  const done = run({
    status: "done",
    stop_reason: "answered",
    answer: "Here you go.",
    outputs: [{ n: 1, tool: "make_thumbnail", asset_id: IMAGE, width: 64, height: 32 }],
  });
  mockApi({
    "GET /v1/me": json(ME),
    "GET /v1/agent/runs": list(done),
    [`GET /v1/agent/runs/${RUN}`]: json(done),
    [`GET /v1/agent/runs/${RUN}/outputs/1`]: new Response(new Blob(["png"]), {
      headers: { "content-type": "image/png" },
    }),
  });
  const { user } = renderApp("/agent");
  const click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => undefined);
  await user.click(await screen.findByRole("button", { name: "Download image 1" }));
  await vi.waitFor(() => {
    expect(click).toHaveBeenCalledTimes(1);
  });
  expect(click.mock.contexts[0]).toHaveProperty("download", "agent-output-1.png");
  click.mockRestore();
  expect(screen.getByText("Make a thumbnail (64×32)")).toBeInTheDocument();
});

it.each([
  ["expired", "approval_expired", "The approval request expired, so the run stopped."],
  ["failed", "server_restarted", "The server restarted while this run was in progress."],
] as const)("explains a run that ended %s", async (status, reason, text) => {
  const ended = run({ status, stop_reason: reason });
  mockApi({
    "GET /v1/me": json(ME),
    "GET /v1/agent/runs": list(ended),
    [`GET /v1/agent/runs/${RUN}`]: json(ended),
  });
  renderApp("/agent");
  expect(await screen.findByText(text)).toBeInTheDocument();
});

it("shows why a start was refused", async () => {
  mockApi({
    "GET /v1/me": json(ME),
    "GET /v1/agent/runs": list(),
    "POST /v1/agent/runs": apiError(503, "busy", "the agent is busy; retry shortly"),
  });
  const { user } = renderApp("/agent");
  await user.type(await screen.findByLabelText("Task"), "hello");
  await user.click(screen.getByRole("button", { name: "Start" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Couldn't start");
});
