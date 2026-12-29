import type { Effort, Model } from "../api";

const PICTURES = {
  low: <svg width="14" height="18" viewBox="0 0 14 18" aria-hidden="true"><ellipse cx="7" cy="13" rx="4" ry="5" fill="currentColor" /></svg>,
  medium: (
    <svg width="16" height="18" viewBox="0 0 16 18" aria-hidden="true">
      <path d="M8 18V9" stroke="currentColor" strokeWidth="2" />
      <path d="M8 10C2 10 1 6 1 3C6 3 8 6 8 10C8 7 10 5 15 5C15 9 12 11 8 10Z" fill="currentColor" />
    </svg>
  ),
  high: (
    <svg width="16" height="18" viewBox="0 0 16 18" aria-hidden="true">
      <path d="M8 18V9" stroke="currentColor" strokeWidth="2" />
      <circle cx="8" cy="6" r="4" fill="none" stroke="currentColor" strokeWidth="3.6" strokeDasharray="2.6 1.59" />
    </svg>
  ),
};
const NAMES = { low: "Low", medium: "Medium", high: "High" };

export function EffortPicker({ model, effort, onPick }: { model: Model; effort: Effort; onPick: (effort: Effort) => void }) {
  return (
    <div className="effort">
      <span aria-hidden="true">Effort</span>
      <div role="group" aria-label="Effort">
        {(["low", "medium", "high"] as const).map((e) => (
          <button key={e} type="button" className="choice" aria-pressed={effort === e} disabled={!model.efforts.includes(e)}
            onClick={() => onPick(e)}>
            {PICTURES[e]}
            {NAMES[e]}
          </button>
        ))}
      </div>
    </div>
  );
}
