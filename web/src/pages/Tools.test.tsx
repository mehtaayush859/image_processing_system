import { screen, waitFor } from "@testing-library/react";

import { CSRF_HEADER } from "@/api/client";
import { renderApp } from "@/test/render";
import { apiError, asset, json, ME, mockApi, png, type Recorded } from "@/test/server";

const PNG_B64 = btoa(String.fromCharCode(137, 80, 78, 71));
const ready = asset({ status: "ready" });
const quarantined = asset({ status: "quarantined", status_reason: "injection_suspected" });

function transformed(thumbnail = false) {
  return json({ image: PNG_B64, thumbnail: thumbnail ? PNG_B64 : null, width: 64, height: 32 });
}

function sentSpec(call: Recorded | undefined): unknown {
  const form = call?.body;
  if (!(form instanceof FormData)) throw new Error("expected a multipart body");
  const spec = form.get("spec");
  if (typeof spec !== "string") throw new Error("expected the spec as a text field");
  return JSON.parse(spec);
}

async function chooseFile(user: ReturnType<typeof renderApp>["user"]) {
  const file = new File([new Uint8Array([137, 80, 78, 71])], "holiday.png", { type: "image/png" });
  await user.upload(screen.getByLabelText(/Choose an image/), file);
  return file;
}

it("builds steps, sends them with the CSRF token, and shows and downloads the result", async () => {
  const server = mockApi({ "GET /v1/me": json(ME), "POST /v1/transform": transformed() });
  const { user } = renderApp("/tools");
  expect(await screen.findByRole("heading", { name: "Tools" })).toBeInTheDocument();
  const file = await chooseFile(user);
  expect(screen.getByRole("button", { name: "Apply" })).toBeDisabled(); // nothing to do yet

  await user.click(screen.getByRole("button", { name: "Rotate right" }));
  await user.click(screen.getByRole("button", { name: "Flip vertically" }));
  await user.click(screen.getByRole("button", { name: "Grayscale" }));
  await user.type(screen.getByLabelText("Width"), "64");
  await user.type(screen.getByLabelText("Height"), "32");
  await user.click(screen.getByRole("button", { name: "Add resize" }));
  await user.click(screen.getByRole("button", { name: "Remove step 2. Flip vertically" }));
  expect(screen.getAllByRole("listitem").map((li) => li.textContent)).toEqual([
    "1. Rotate 90° clockwiseRemove",
    "2. GrayscaleRemove",
    "3. Resize to 64 × 32Remove",
  ]);

  await user.click(screen.getByRole("button", { name: "Apply" }));
  expect(await screen.findByText("64 × 32 PNG")).toBeInTheDocument();
  const [call] = server.find("POST /v1/transform");
  expect(call?.headers.get(CSRF_HEADER)).toBe(ME.csrf_token);
  expect(sentSpec(call)).toEqual({
    ops: [
      { op: "rotate", degrees_cw: 90 },
      { op: "grayscale" },
      { op: "resize", width: 64, height: 32 },
    ],
  });
  expect((call?.body as FormData).get("image")).toBeInstanceOf(Blob);
  expect(((call?.body as FormData).get("image") as Blob).size).toBe(file.size);
  expect(screen.getByRole("img", { name: "The transformed image" })).toHaveAttribute("src");

  const click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => undefined);
  await user.click(screen.getByRole("button", { name: "Download PNG" }));
  expect(click).toHaveBeenCalledTimes(1);
  expect(click.mock.contexts[0]).toHaveProperty("download", "holiday-edited.png");
  click.mockRestore();
});

it("asks for a thumbnail inside the chosen square", async () => {
  const server = mockApi({ "GET /v1/me": json(ME), "POST /v1/transform": transformed(true) });
  const { user } = renderApp("/tools");
  await screen.findByRole("heading", { name: "Tools" });
  await chooseFile(user);
  await user.click(screen.getByRole("checkbox", { name: "Also make a thumbnail" }));
  const side = screen.getByLabelText("Fit inside a square of (px)");
  await user.clear(side);
  expect(screen.getByRole("button", { name: "Apply" })).toBeDisabled();
  await user.type(side, "128");
  await user.click(screen.getByRole("button", { name: "Apply" }));
  const click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => undefined);
  await user.click(await screen.findByRole("button", { name: "Download thumbnail" }));
  expect(click.mock.contexts[0]).toHaveProperty("download", "holiday-thumbnail.png");
  click.mockRestore();
  expect(sentSpec(server.find("POST /v1/transform")[0])).toEqual({
    ops: [],
    thumbnail: { max_width: 128, max_height: 128 },
  });
});

it("refuses resize sides the server would refuse", async () => {
  mockApi({ "GET /v1/me": json(ME) });
  const { user } = renderApp("/tools");
  await screen.findByRole("heading", { name: "Tools" });
  await chooseFile(user);
  await user.type(screen.getByLabelText("Width"), "9000");
  await user.type(screen.getByLabelText("Height"), "10");
  expect(screen.getByText("1 to 8192")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Add resize" })).toBeDisabled();
});

it("stops adding steps at the server's limit", async () => {
  mockApi({ "GET /v1/me": json(ME) });
  const { user } = renderApp("/tools");
  await screen.findByRole("heading", { name: "Tools" });
  await chooseFile(user);
  const grayscale = screen.getByRole("button", { name: "Grayscale" });
  for (let i = 0; i < 10; i += 1) await user.click(grayscale);
  expect(grayscale).toBeDisabled();
  expect(screen.getAllByRole("listitem")).toHaveLength(10);
  await user.click(screen.getByRole("button", { name: "Clear steps" }));
  expect(screen.getByText("No steps yet.")).toBeInTheDocument();
});

it("clears a result once the steps change", async () => {
  mockApi({ "GET /v1/me": json(ME), "POST /v1/transform": transformed() });
  const { user } = renderApp("/tools");
  await screen.findByRole("heading", { name: "Tools" });
  await chooseFile(user);
  await user.click(screen.getByRole("button", { name: "Grayscale" }));
  await user.click(screen.getByRole("button", { name: "Apply" }));
  expect(await screen.findByText("64 × 32 PNG")).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Rotate left" }));
  expect(screen.queryByText("64 × 32 PNG")).not.toBeInTheDocument();
});

it("shows a refused transform with its request ID", async () => {
  mockApi({
    "GET /v1/me": json(ME),
    "POST /v1/transform": apiError(422, "limit_exceeded", "output would be too large"),
  });
  const { user } = renderApp("/tools");
  await screen.findByRole("heading", { name: "Tools" });
  await chooseFile(user);
  await user.click(screen.getByRole("button", { name: "Rotate 180°" }));
  await user.click(screen.getByRole("button", { name: "Apply" }));
  const alert = await screen.findByRole("alert");
  expect(alert).toHaveTextContent("Transform failed");
  expect(alert).toHaveTextContent("Request ID: req-123");
});

it("transforms one of your ready images", async () => {
  const server = mockApi({
    "GET /v1/me": json(ME),
    [`GET /v1/assets/${ready.id}`]: json(ready),
    [`GET /v1/assets/${ready.id}/content`]: () => png(),
    "POST /v1/transform": transformed(),
  });
  const { user } = renderApp(`/tools?asset=${ready.id}`);
  expect(await screen.findByRole("link", { name: ready.id })).toHaveAttribute(
    "href",
    `/assets/${ready.id}`,
  );
  expect(screen.queryByLabelText(/Choose an image/)).not.toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Grayscale" }));
  await user.click(screen.getByRole("button", { name: "Apply" }));
  await screen.findByText("64 × 32 PNG");
  expect(server.find(`GET /v1/assets/${ready.id}/content`)).toHaveLength(1);
  // jsdom's FormData cannot read Node's fetch Blob, so the bytes themselves are checked in e2e.
  expect((server.find("POST /v1/transform")[0]?.body as FormData).get("image")).toBeInstanceOf(
    Blob,
  );
});

it("never fetches a quarantined image", async () => {
  const server = mockApi({
    "GET /v1/me": json(ME),
    [`GET /v1/assets/${quarantined.id}`]: json(quarantined),
  });
  renderApp(`/tools?asset=${quarantined.id}`);
  expect(await screen.findByText("Only ready images can be transformed.")).toBeInTheDocument();
  await waitFor(() => {
    expect(server.find(`GET /v1/assets/${quarantined.id}`)).toHaveLength(1);
  });
  expect(server.find(`GET /v1/assets/${quarantined.id}/content`)).toHaveLength(0);
});

it("explains a missing image", async () => {
  mockApi({
    "GET /v1/me": json(ME),
    [`GET /v1/assets/${ready.id}`]: apiError(404, "not_found", "no such asset"),
  });
  renderApp(`/tools?asset=${ready.id}`);
  expect(await screen.findByRole("alert")).toHaveTextContent("Can't open this image");
});

it("ignores a malformed image link and offers the file picker", async () => {
  const server = mockApi({ "GET /v1/me": json(ME) });
  renderApp("/tools?asset=../keys");
  expect(await screen.findByText(/That image link is not valid/)).toBeInTheDocument();
  expect(screen.getByLabelText(/Choose an image/)).toBeInTheDocument();
  expect(server.calls.every((c) => c.path === "/v1/me")).toBe(true);
});
