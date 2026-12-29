import { render, screen } from "@testing-library/react";
import { expect, it } from "vitest";
import { CREDIT } from "../test/fake";
import { CreditSun } from "./CreditSun";

const arcs = (box: HTMLElement) => box.querySelectorAll("[data-arc]").length;

it("sun shows six arcs and the estimate", () => {
  const { container } = render(<CreditSun credit={CREDIT} />);
  expect(arcs(container)).toBe(6);
  expect(screen.getByRole("img", { name: /^About \$56\.60 left today/ })).toBeInTheDocument();
  expect(screen.getByText("Estimated. Using key 10, five more ready.")).toBeInTheDocument();
});

it("leaves out keys that TAMU refuses", () => {
  const keys = CREDIT.keys.map((k, i) => (i > 1 ? { ...k, state: "rejected" as const } : k));
  const { container } = render(<CreditSun credit={{ ...CREDIT, left: 16.6, keys }} />);
  expect(arcs(container)).toBe(2);
  expect(screen.getByText("Estimated. Using key 10, one more ready.")).toBeInTheDocument();
});

it("sun handles none and all spent", () => {
  const at = new Date();
  at.setHours(23, 58, 0, 0);
  const spent = CREDIT.keys.map((k) => ({ ...k, state: "spent" as const, spent: 10 }));
  const { container, rerender } = render(<CreditSun credit={{ left: 0, total: 60, active: null, keys: spent, ready_at: at.getTime() / 1000 }} />);
  expect(screen.getByText("No credit left. Back at 11:58 PM.")).toBeInTheDocument();
  rerender(<CreditSun credit={{ left: 0, total: 60, active: null, keys: spent, ready_at: at.getTime() / 1000 + 600 }} />);
  expect(screen.getByText("No credit left. Back tomorrow at 12:08 AM.")).toBeInTheDocument();
  rerender(<CreditSun credit={{ left: 0, total: 0, active: null, keys: [], ready_at: null }} />);
  expect(arcs(container)).toBe(0);
  expect(screen.getByText("No key works. Check tamu.env on the Mac.")).toBeInTheDocument();
});
