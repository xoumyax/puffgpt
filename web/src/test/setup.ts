import "@testing-library/jest-dom/vitest";
import { cleanup } from "@testing-library/react";
import { afterEach, beforeEach, vi } from "vitest";
import { device } from "./fake";

beforeEach(() => {
  device.dark = device.touch = false;
  vi.stubGlobal("matchMedia", (query: string) => device.media(query));
  window.scrollTo = () => {};
  Element.prototype.scrollIntoView = () => {};
  // jsdom has the dialog element, but not its opening and closing
  HTMLDialogElement.prototype.showModal ??= function (this: HTMLDialogElement) { this.open = true; };
  HTMLDialogElement.prototype.close ??= function (this: HTMLDialogElement) { this.open = false; };
  history.replaceState(null, "", "/");
  localStorage.clear();
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});
