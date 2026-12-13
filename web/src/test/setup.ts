import "@testing-library/jest-dom/vitest";

import { cleanup } from "@testing-library/react";
import { afterEach, vi } from "vitest";

import { setCsrfToken } from "@/api/client";

// jsdom has no <dialog> modal API and no blob: URLs; give them minimal, faithful stand-ins.
HTMLDialogElement.prototype.showModal = function showModal(this: HTMLDialogElement) {
  this.setAttribute("open", "");
};
HTMLDialogElement.prototype.close = function close(this: HTMLDialogElement) {
  this.removeAttribute("open");
  this.dispatchEvent(new Event("close"));
};
let blobs = 0;
URL.createObjectURL = vi.fn(() => `blob:test/${String((blobs += 1))}`);
URL.revokeObjectURL = vi.fn();

afterEach(() => {
  cleanup();
  setCsrfToken(null);
  vi.unstubAllGlobals();
});
