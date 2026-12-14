import { act, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import { ProductTour } from "./ProductTour";

afterEach(() => {
  vi.useRealTimers();
});

/** Fake timers drive the scripted demos; they still advance with real time so user-event works. */
function setup() {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  const user = userEvent.setup({ advanceTimers: (ms) => vi.advanceTimersByTime(ms) });
  render(<ProductTour />);
  return { user };
}

/** Each agent step schedules the next one after React re-renders: advance one step at a time. */
function agentSteps() {
  for (let step = 0; step < 2; step += 1) {
    act(() => {
      vi.advanceTimersByTime(1100);
    });
  }
}

const tab = (name: string) => screen.getByRole("tab", { name });
const panel = () => screen.getByRole("tabpanel");

it("is a keyboard-operable tab list", async () => {
  const { user } = setup();
  expect(tab("Search")).toHaveAttribute("aria-selected", "true");
  expect(panel()).toHaveAccessibleName("Search");

  tab("Search").focus();
  await user.keyboard("{ArrowRight}");
  expect(tab("Ask")).toHaveFocus();
  expect(tab("Ask")).toHaveAttribute("aria-selected", "true");
  expect(tab("Search")).toHaveAttribute("tabindex", "-1");

  await user.keyboard("{End}");
  expect(tab("Agent")).toHaveFocus();
  await user.keyboard("{ArrowRight}");
  expect(tab("Search")).toHaveFocus();
  await user.keyboard("{ArrowLeft}");
  expect(tab("Agent")).toHaveFocus();
  await user.keyboard("{Home}");
  expect(tab("Search")).toHaveAttribute("aria-selected", "true");
  await user.keyboard("a");
  expect(tab("Search")).toHaveFocus();
});

it("search: only clean images are returned; a quarantined match is explained", async () => {
  const { user } = setup();
  const results = () => within(screen.getByRole("list", { name: "Results" }));
  expect(results().getByText("shipping-label.png")).toBeInTheDocument();
  expect(within(panel()).getByText("Tracking", { selector: "mark" })).toBeInTheDocument();

  await user.click(screen.getByRole("button", { name: "revenue" }));
  expect(screen.getByRole("button", { name: "revenue" })).toHaveAttribute("aria-pressed", "true");
  expect(results().getByText("revenue-chart.png")).toBeInTheDocument();

  await user.click(screen.getByRole("button", { name: "invoice" }));
  expect(screen.queryByRole("list", { name: "Results" })).not.toBeInTheDocument();
  expect(screen.getByText("No results for “invoice”.")).toBeInTheDocument();
  expect(
    screen.getByText(/but it is\s+quarantined, so search never returns it/),
  ).toBeInTheDocument();
});

it("ask: cited answers, and no answer from a quarantined image", async () => {
  const { user } = setup();
  await user.click(tab("Ask"));
  expect(screen.getByText(/^TRK 4419 0712 8830/)).toBeInTheDocument();
  expect(screen.getByText("shipping-label.png")).toBeInTheDocument();

  await user.click(screen.getByRole("button", { name: "Which month had the highest revenue?" }));
  expect(screen.getByText(/^June, at 72k/)).toBeInTheDocument();
  expect(screen.getByText("revenue-chart.png")).toBeInTheDocument();

  await user.click(screen.getByRole("button", { name: "How much do we owe Halden Supply?" }));
  expect(screen.getByText("I couldn't find that in your images.")).toBeInTheDocument();
  expect(screen.getByText(/the quarantined invoice/)).toBeInTheDocument();
  expect(screen.queryByText(/^Source:/)).not.toBeInTheDocument();
});

it("transform: lists the chosen steps and resets", async () => {
  const { user } = setup();
  await user.click(tab("Transform"));
  expect(screen.getByText("No changes yet.")).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Rotate 90°" }));
  await user.click(screen.getByRole("button", { name: "Rotate 90°" }));
  await user.click(screen.getByRole("button", { name: "Flip" }));
  await user.click(screen.getByRole("button", { name: "Grayscale" }));
  await user.click(screen.getByRole("button", { name: "Thumbnail" }));
  expect(
    screen.getByText("Steps: rotate 180° → flip horizontal → grayscale → thumbnail 128 px"),
  ).toBeInTheDocument();
  expect(screen.getByRole("img")).toHaveClass("rotate-180", "-scale-x-100", "grayscale");

  await user.click(screen.getByRole("button", { name: "Reset" }));
  expect(screen.getByText("No changes yet.")).toBeInTheDocument();
});

it("agent: a read-only step runs, a side effect waits for approval", async () => {
  const { user } = setup();
  await user.click(tab("Agent"));
  expect(screen.queryByText("search_images")).not.toBeInTheDocument();
  agentSteps();
  expect(screen.getByText("search_images")).toBeInTheDocument();
  expect(screen.getByText("make_thumbnail")).toBeInTheDocument();

  await user.click(screen.getByRole("button", { name: "Deny" }));
  expect(screen.getByText(/Nothing was created/)).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Approve" })).not.toBeInTheDocument();

  await user.click(screen.getByRole("button", { name: "Run it again" }));
  expect(screen.queryByText("make_thumbnail")).not.toBeInTheDocument();
  agentSteps();
  await user.click(screen.getByRole("button", { name: "Approve" }));
  expect(screen.getByText(/Thumbnail created after your approval/)).toBeInTheDocument();
});
