import { useState } from "react";
import { api, type FileView, type MessageView } from "../api";
import { useAttempt } from "../app-context";
import { FileChip, useFiles } from "./FileChip";

type Whole = { chatId: string; model: { slug: string; name: string }; onStarted: () => void };

/** A long file was only searched. This offers to read all of it, and says first what that costs. */
function ReadWhole({ file, question, chatId, model, onStarted }: { file: FileView; question: string } & Whole) {
  const { problem, attempt } = useAttempt();
  const [price, setPrice] = useState<{ cost: number; parts: number }>();
  const [asked, setAsked] = useState(question);
  if (!price)
    return (
      <>
        <button type="button" className="quiet" onClick={async () => setPrice(await attempt(() => api.wholeCost(file.id, model.slug)))}>
          Read the whole file
        </button>
        {problem && <p role="alert" className="problem">{problem}</p>}
      </>
    );
  return (
    <div className="whole">
      <label>
        What should the reply cover?
        <textarea rows={2} value={asked} onChange={(e) => setAsked(e.target.value)} />
      </label>
      <p>{`${model.name} reads all of it, in ${price.parts} ${price.parts === 1 ? "part" : "parts"}. About $${price.cost.toFixed(2)}.`}</p>
      {problem && <p role="alert" className="problem">{problem}</p>}
      <div>
        <button type="button" className="send" onClick={async () => {
          if (await attempt(() => api.readWhole(chatId, file.id, asked))) {
            setPrice(undefined);
            onStarted();
          }
        }}>Read it all</button>
        <button type="button" className="quiet" onClick={() => setPrice(undefined)}>Cancel</button>
      </div>
    </div>
  );
}

export function Message({ message, ...whole }: { message: MessageView } & Whole) {
  const [files] = useFiles(message.files);
  return (
    <div className="message">
      {files.map((f) => (
        <div key={f.id} className="message-file">
          <FileChip file={f} />
          {f.searched && f.status === "ready" && <ReadWhole file={f} question={message.text} {...whole} />}
        </div>
      ))}
      {message.text && <p>{message.text}</p>}
    </div>
  );
}
