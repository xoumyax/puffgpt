import { useState, type FormEvent } from "react";
import { useAttempt } from "../app-context";
import { Dialog } from "./Dialog";
import { Field } from "./Field";

export function NameDialog<T>({ title, label, first = "", button, save, onDone, onClose }: {
  title: string; label: string; first?: string; button: string; save: (name: string) => Promise<T>; onDone: (saved: T) => void; onClose: () => void;
}) {
  const { problem, attempt } = useAttempt();
  const [name, setName] = useState(first);
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!name.trim()) return;
    const saved = await attempt(() => save(name.trim()));
    if (saved) onDone(saved);
  };
  return (
    <Dialog label={title} onClose={onClose}>
      <form onSubmit={submit}>
        <h2>{title}</h2>
        <Field label={label} value={name} maxLength={100} error={problem} autoFocus onChange={(e) => setName(e.target.value)} />
        <div className="dialog-buttons">
          <button type="submit" className="send">{button}</button>
          <button type="button" className="quiet" onClick={onClose}>Cancel</button>
        </div>
      </form>
    </Dialog>
  );
}
