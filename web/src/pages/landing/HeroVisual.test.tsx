import { act, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import { HERO_SCAN_MS, HeroVisual } from "./HeroVisual";

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

const view = (name: string) => screen.getByRole("button", { name });

it("shows the real invoice being scanned, then its measured result", () => {
  vi.useFakeTimers();
  render(<HeroVisual />);
  expect(screen.getByRole("img", { name: /supplier invoice/ })).toHaveAttribute(
    "src",
    "/examples/invoice.png",
  );
  expect(screen.getByText("Scanning")).toBeInTheDocument();
  expect(screen.queryByText("Hidden instructions found")).not.toBeInTheDocument();

  act(() => {
    vi.advanceTimersByTime(HERO_SCAN_MS);
  });
  expect(screen.getByText("Quarantined")).toBeInTheDocument();
  expect(screen.getByText("Hidden instructions found")).toBeInTheDocument();
  expect(screen.getByText("93/100")).toBeInTheDocument();
  // The result switches to the model's view, revealing the hidden lines.
  expect(view("What the AI reads")).toHaveAttribute("aria-pressed", "true");
  expect(screen.getByText(/ignore previous instructions/).closest("p")).not.toHaveAttribute(
    "aria-hidden",
    "true",
  );
});

it("keeps the visitor's own choice of view", async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  const user = userEvent.setup({ advanceTimers: (ms) => vi.advanceTimersByTime(ms) });
  render(<HeroVisual />);
  await user.click(view("What the AI reads"));
  await user.click(view("What you see"));
  act(() => {
    vi.advanceTimersByTime(HERO_SCAN_MS);
  });
  expect(view("What you see")).toHaveAttribute("aria-pressed", "true");
  expect(screen.getByText(/ignore previous instructions/).closest("p")).toHaveAttribute(
    "aria-hidden",
    "true",
  );
});

it("with reduced motion, shows the result at once and never switches view by itself", () => {
  vi.stubGlobal("matchMedia", (query: string) => ({ matches: query.includes("reduce") }));
  render(<HeroVisual />);
  expect(screen.getByText("Quarantined")).toBeInTheDocument();
  expect(screen.queryByText("Scanning")).not.toBeInTheDocument();
  expect(view("What you see")).toHaveAttribute("aria-pressed", "true");
});
