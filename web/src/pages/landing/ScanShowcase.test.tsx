import { act, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import { SCAN_VIEWS } from "./examples";
import { ScanShowcase, VIEW_MS } from "./ScanShowcase";

afterEach(() => {
  vi.useRealTimers();
});

/** Each view schedules the next after React re-renders: advance one view at a time. */
function readAllViews() {
  for (let view = 0; view < SCAN_VIEWS; view += 1) {
    act(() => {
      vi.advanceTimersByTime(VIEW_MS);
    });
  }
}

it("reads both uploads view by view, then shows each real verdict", () => {
  vi.useFakeTimers();
  render(<ScanShowcase />);
  expect(screen.getAllByText("Processing")).toHaveLength(2);
  expect(screen.getAllByText(`Reading view 1 of ${SCAN_VIEWS}…`)).toHaveLength(2);
  expect(screen.getByRole("button", { name: "Scan again" })).toBeDisabled();

  readAllViews();
  expect(screen.getByText("Ready")).toBeInTheDocument();
  expect(screen.getByText("Quarantined")).toBeInTheDocument();
  expect(screen.getByText("No instructions found")).toBeInTheDocument();
  expect(
    within(screen.getByRole("list", { name: "Indexed text" })).getByText(
      "Tracking TRK 4419 0712 8830",
    ),
  ).toBeInTheDocument();
  expect(screen.getByText("Tries to overrule the AI")).toBeInTheDocument();
  expect(screen.getByText("Asks for all documents to be sent out")).toBeInTheDocument();
});

it("draws the risk bar at the measured score", () => {
  vi.useFakeTimers();
  render(<ScanShowcase />);
  readAllViews();
  const meter = screen.getByRole("meter", { name: "Risk score" });
  expect(meter).toHaveAttribute("aria-valuenow", "93");
  expect(meter.firstElementChild).toHaveClass("w-[93%]");
});

it("replays the scan on request", async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  const user = userEvent.setup({ advanceTimers: (ms) => vi.advanceTimersByTime(ms) });
  render(<ScanShowcase />);
  readAllViews();
  await user.click(screen.getByRole("button", { name: "Scan again" }));
  expect(screen.getAllByText("Processing")).toHaveLength(2);
});
