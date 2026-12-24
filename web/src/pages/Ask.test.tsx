import { screen } from "@testing-library/react";

import { renderApp } from "@/test/render";
import { apiError, json, ME, mockApi } from "@/test/server";

const CITED = "01JF0000000000000000000ABC";

it("shows the answer as plain text with links to cited images only", async () => {
  const answer = "Total was $42. <a href='https://evil.example'>click</a> **bold**";
  const server = mockApi({
    "GET /v1/me": json(ME),
    "POST /v1/ask": json({
      answer,
      grounded: true,
      citations: [CITED, "javascript:alert(1)"],
      sources: 3,
      rankers: ["keyword"],
    }),
  });
  const { user, container } = renderApp("/ask");
  await user.type(await screen.findByLabelText("Your question"), "What was the total?");
  expect(screen.getByText("19/500")).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Ask" }));
  expect(await screen.findByText(answer)).toBeInTheDocument();
  expect(server.find("POST /v1/ask")[0]?.body).toEqual({ question: "What was the total?" });
  const links = Array.from(container.querySelectorAll("main a")).map((a) => a.getAttribute("href"));
  expect(links).toEqual([`/assets/${CITED}`]); // no link from the answer, no bogus citation
  expect(screen.getByText(/Read 3 image\(s\)/)).toBeInTheDocument();
});

it("says when nothing in the library answered", async () => {
  mockApi({
    "GET /v1/me": json(ME),
    "POST /v1/ask": json({
      answer: "I don't know.",
      grounded: false,
      citations: [],
      sources: 0,
      rankers: [],
    }),
  });
  const { user } = renderApp("/ask");
  await user.type(await screen.findByLabelText("Your question"), "Anything?");
  await user.click(screen.getByRole("button", { name: "Ask" }));
  expect(
    await screen.findByText("Nothing in your images answered this question."),
  ).toBeInTheDocument();
});

it.each([
  ["no model configured (route absent)", apiError(404, "not_found", "not found")],
  ["model down", apiError(503, "unavailable", "language model is unavailable")],
])("explains when Ask is off: %s", async (_, response) => {
  mockApi({ "GET /v1/me": json(ME), "POST /v1/ask": response });
  const { user } = renderApp("/ask");
  await user.type(await screen.findByLabelText("Your question"), "Hi");
  await user.click(screen.getByRole("button", { name: "Ask" }));
  expect(await screen.findByText("Ask isn't available right now")).toBeInTheDocument();
});

it("shows other errors", async () => {
  mockApi({
    "GET /v1/me": json(ME),
    "POST /v1/ask": apiError(503, "busy", "too many questions in progress"),
  });
  const { user } = renderApp("/ask");
  await user.type(await screen.findByLabelText("Your question"), "Hi");
  await user.click(screen.getByRole("button", { name: "Ask" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Too many questions in progress.");
});

it("does not send an empty question", async () => {
  const server = mockApi({ "GET /v1/me": json(ME) });
  const { user } = renderApp("/ask");
  await user.type(await screen.findByLabelText("Your question"), "   ");
  expect(screen.getByRole("button", { name: "Ask" })).toBeDisabled();
  expect(server.find("POST /v1/ask")).toHaveLength(0);
});

it("tells the user a local model is slow while it answers", async () => {
  let reply: (r: Response) => void = () => undefined;
  mockApi({
    "GET /v1/me": json(ME),
    "POST /v1/ask": () =>
      new Promise<Response>((resolve) => {
        reply = resolve;
      }),
  });
  const { user } = renderApp("/ask");
  await user.type(await screen.findByLabelText("Your question"), "What was the total?");
  await user.click(screen.getByRole("button", { name: "Ask" }));
  expect(await screen.findByText(/can take a minute or two/)).toBeInTheDocument();
  reply(json({ answer: "Done.", grounded: true, citations: [], sources: 1, rankers: [] }));
  expect(await screen.findByText("Done.")).toBeInTheDocument();
  expect(screen.queryByText(/can take a minute or two/)).not.toBeInTheDocument();
});
