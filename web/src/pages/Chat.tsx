import { useEffect, useState } from "react";
import { api, type OpenChat } from "../api";
import { useAttempt } from "../app-context";
import { Composer } from "../components/Composer";

export function Chat({ id }: { id: string }) {
  const { attempt } = useAttempt();
  const [open, setOpen] = useState<OpenChat>();
  useEffect(() => void attempt(() => api.chat(id)).then(setOpen), [id, attempt]);
  return open ? <Composer chat={open.chat} files={open.files} onSent={() => {}} /> : null;
}
