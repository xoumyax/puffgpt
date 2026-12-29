import { useEffect, useRef, type ReactNode } from "react";

/** A question on top of the page. The browser keeps the focus inside, and Escape closes it. */
export function Dialog({ label, onClose, children }: { label: string; onClose: () => void; children: ReactNode }) {
  const dialog = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const element = dialog.current!, before = document.activeElement;
    element.showModal();
    return () => {
      element.close();
      if (before instanceof HTMLElement && before.isConnected) before.focus();
    };
  }, []);
  return (
    <dialog ref={dialog} aria-label={label} onCancel={(e) => {
      e.preventDefault();
      onClose();
    }}>{children}</dialog>
  );
}
