import type { Credit } from "../api";

const GAP = 1.4;
const ARC = "M36 90A74 74 0 0 1 184 90";
const COUNT = ["no", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten"];
const count = (n: number) => COUNT[n] ?? String(n);

export function clock(seconds: number): string {
  const then = new Date(seconds * 1000);
  const time = then.toLocaleTimeString("en-US", { hour: "numeric", minute: "2-digit" });
  return then.toDateString() === new Date().toDateString() ? `at ${time}` : `tomorrow at ${time}`;
}

function words({ active, ready_at }: Credit, working: number, ready: number): string {
  if (!working) return "No key works. Check tamu.env on the Mac.";
  if (active === null) return ready_at ? `No credit left. Back ${clock(ready_at)}.` : "No credit left.";
  return `Estimated. Using key ${active}, ${ready > 1 ? `${count(ready - 1)} more ready` : "the last one ready"}.`;
}

/** Credit left today: one piece of the arc for each key that works, and the sun where the spending is. */
export function CreditSun({ credit }: { credit: Credit }) {
  const keys = credit.keys.filter((k) => k.state !== "rejected");
  const ready = keys.filter((k) => k.state === "ready").length;
  const daily = credit.total / keys.length;
  const used = keys.map((k) => (k.state === "spent" ? 1 : Math.min(1, k.spent / daily)));
  const at = Math.max(0, keys.findIndex((k) => k.number === credit.active));
  const along = !keys.length || credit.active === null ? 1 : (at + used[at]) / keys.length;
  const angle = Math.PI * Math.min(0.985, Math.max(0.015, along));
  const dollars = `$${credit.left.toFixed(2)}`;
  const said = words(credit, keys.length, ready);
  return (
    <div className="credit">
      <svg viewBox="0 0 220 104" role="img" aria-label={`About ${dollars} left today. ${said}`}>
        {keys.map((key, i) => {
          const piece = (from: number, length: number, className: string) =>
            length > 0 && (
              <path d={ARC} pathLength={keys.length * 10} fill="none" strokeWidth="13" className={className}
                strokeDasharray={`${length} ${keys.length * 10}`} strokeDashoffset={-(i * 10 + GAP / 2 + from)} />
            );
          const whole = 10 - GAP;
          return (
            <g key={key.number} data-arc>
              {piece(0, whole * used[i], "s-line")}
              {piece(whole * used[i], whole * (1 - used[i]), "s-h3")}
            </g>
          );
        })}
        <circle cx={110 - 74 * Math.cos(angle)} cy={90 - 74 * Math.sin(angle)} r="13" strokeWidth="3" className="f-sun s-side" />
        <text x="110" y="70" textAnchor="middle" className="credit-sum">{dollars}</text>
        <text x="110" y="89" textAnchor="middle" className="credit-words">left today</text>
      </svg>
      <p>{said}</p>
    </div>
  );
}
