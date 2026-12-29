import { useEffect, useState } from "react";

const HOPELESS = "Select the text to copy it";

export function CopyButton({ copy }: { copy: () => Promise<void> }) {
  const [said, setSaid] = useState("Copy");
  useEffect(() => {
    if (said !== "Copied") return;
    const timer = setTimeout(() => setSaid("Copy"), 2000);
    return () => clearTimeout(timer);
  }, [said]);
  return (
    <button type="button" className="quiet copy" onClick={() => copy().then(() => setSaid("Copied"), () => setSaid(HOPELESS))}>{said}</button>
  );
}
