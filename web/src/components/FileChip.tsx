import { useEffect, useState } from "react";
import { api, type FileView } from "../api";

const TYPES = /\.(pdf|txt|md)$/i;
export const ACCEPT = ".pdf,.txt,.md";

/** What is wrong with a file before it is sent, in words. */
export function wrongWith(file: File): string {
  if (!TYPES.test(file.name)) return "Choose a PDF, TXT or MD file.";
  if (file.size >= 10 * 1024 * 1024) return `${file.name} is too large. Choose a file under 10 MB.`;
  return "";
}

/** Files in a list, looked at again every second for as long as one is being read. */
export function useFiles(first: FileView[]) {
  const [files, setFiles] = useState(first);
  const reading = files.filter((f) => f.status === "reading").map((f) => f.id).join();
  useEffect(() => {
    if (!reading) return;
    const timer = setInterval(async () => {
      const found = await Promise.all(reading.split(",").map((id) => api.file(id).catch(() => null)));
      setFiles((all) => all.map((f) => found.find((n) => n?.id === f.id) ?? f));
    }, 1000);
    return () => clearInterval(timer);
  }, [reading]);
  return [files, setFiles] as const;
}

function noteOn(file: FileView): string {
  if (file.status === "reading") return "Reading";
  if (file.searched && file.status === "ready") return "Only the parts that fit your question were used";
  return file.note || "Ready";
}

export function FileChip({ file, onRemove }: { file: FileView; onRemove?: () => void }) {
  return (
    <div className="file" data-status={file.status}>
      <span className="file-name">{file.name}</span>
      <span className="file-note">{noteOn(file)}</span>
      {onRemove && <button type="button" className="quiet" aria-label={`Remove ${file.name}`} onClick={onRemove}>Remove</button>}
    </div>
  );
}
