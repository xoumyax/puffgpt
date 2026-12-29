import type { MessageView } from "../api";
import { clock } from "./CreditSun";

const WORDS: Partial<Record<MessageView["status"], string>> = {
  stopped: "Stopped", cut_off: "The reply was cut off", length: "The reply reached its length limit", waiting: "Not answered yet",
};

/** What became of a reply that did not end well, and what can be done. */
export function Notice({ message, onAgain, onContinue }: { message: MessageView; onAgain?: () => void; onContinue?: () => void }) {
  const { status, note, text, ready_at } = message;
  if (status === "done" || status === "streaming") return null;
  const goesOn = !!text && status !== "failed" && status !== "waiting";
  const act = goesOn ? onContinue : onAgain;
  return (
    <div className="notice">
      {WORDS[status] && <strong>{WORDS[status]}</strong>}
      {note && <span>{note}</span>}
      {status === "waiting" && ready_at && <span>{`Credit is back ${clock(ready_at)}.`}</span>}
      {act && <button type="button" className="quiet" onClick={act}>{goesOn ? "Continue" : "Try again"}</button>}
    </div>
  );
}
