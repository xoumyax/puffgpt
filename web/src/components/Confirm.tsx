import { useAttempt } from "../app-context";
import { Dialog } from "./Dialog";

export function Confirm({ question, detail, act, onDone, onClose }: {
  question: string; detail?: string; act: () => Promise<unknown>; onDone: () => void; onClose: () => void;
}) {
  const { problem, attempt } = useAttempt();
  return (
    <Dialog label={question} onClose={onClose}>
      <h2>{question}</h2>
      {detail && <p>{detail}</p>}
      {problem && <p role="alert" className="problem">{problem}</p>}
      <div className="dialog-buttons">
        <button type="button" className="send danger" onClick={async () => (await attempt(act)) && onDone()}>Delete</button>
        <button type="button" className="quiet" onClick={onClose}>Keep it</button>
      </div>
    </Dialog>
  );
}
