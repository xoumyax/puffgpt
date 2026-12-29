import { useCallback, useEffect, useRef, useState, type TextareaHTMLAttributes } from "react";
import { Problem } from "../api";
import { useApp } from "../app-context";

const PAUSE = 800;
const TRY_AGAIN = 5000;

/** A text box that saves by itself: when typing stops, and when the page is left. */
export function SavedText({ label, first, save, ...rest }: {
  label: string; first: string; save: (text: string) => Promise<unknown>;
} & TextareaHTMLAttributes<HTMLTextAreaElement>) {
  const { signedOut } = useApp();
  const [text, setText] = useState(first);
  const [said, setSaid] = useState("");
  const now = useRef(first), stored = useRef(first), saver = useRef(save);
  saver.current = save;
  const timer = useRef<ReturnType<typeof setTimeout>>(undefined);

  const store = useCallback(async () => {
    clearTimeout(timer.current);
    const sent = now.current, before = stored.current;
    if (sent === before) return;
    stored.current = sent; // not twice, if the page is left while this is on its way
    try {
      await saver.current(sent);
      if (now.current === sent) setSaid("Saved");
    } catch (error) {
      if (!(error instanceof Problem)) throw error;
      if (stored.current === sent) stored.current = before;
      if (error.status === 401) return signedOut();
      if (error.status >= 400 && error.status < 500) return setSaid(`Not saved: ${error.message}`);
      setSaid(`Not saved yet: ${error.message}`);
      timer.current = setTimeout(store, TRY_AGAIN);
    }
  }, [signedOut]);

  useEffect(() => {
    const leave = () => void store();
    addEventListener("pagehide", leave);
    return () => {
      removeEventListener("pagehide", leave);
      leave();
    };
  }, [store]);

  return (
    <div className="saved-text">
      <label>
        {label}
        <textarea {...rest} value={text} maxLength={20_000} onChange={(e) => {
          setText((now.current = e.target.value));
          setSaid("");
          clearTimeout(timer.current);
          timer.current = setTimeout(store, PAUSE);
        }} />
      </label>
      <p role="status" className="hint">{said}</p>
    </div>
  );
}
