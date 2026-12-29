import { useCallback, useEffect, useState } from "react";
import { api, Problem, type FileView, type Project as ProjectView } from "../api";
import { useApp, useAttempt } from "../app-context";
import { ACCEPT, FileChip, useFiles, wrongWith } from "../components/FileChip";
import { MemoryList } from "../components/MemoryList";
import { ProjectMenu } from "../components/RowMenu";
import { SavedText } from "../components/SavedText";
import { Link } from "../route";

function Files({ first, projectId, onChanged }: { first: FileView[]; projectId: string; onChanged: () => void }) {
  const { problem, setProblem, attempt } = useAttempt();
  const [files, setFiles] = useFiles(first);
  const [adding, setAdding] = useState("");
  const add = async (file: File) => {
    const wrong = wrongWith(file);
    if (wrong) return setProblem(wrong);
    setAdding(file.name);
    const found = await attempt(() => api.upload(file, { project_id: projectId }));
    setAdding("");
    if (!found) return;
    setFiles((all) => [...all, found]);
    onChanged();
  };
  return (
    <section>
      <h2>Files</h2>
      <div className="files">
        {files.map((f) => (
          <FileChip key={f.id} file={f} onRemove={async () => {
            if (!(await attempt(() => api.deleteFile(f.id)))) return;
            setFiles((all) => all.filter((o) => o.id !== f.id));
            onChanged();
          }} />
        ))}
      </div>
      <label className="pill strong add-file">
        Add a file
        <input type="file" accept={ACCEPT} disabled={!!adding} onChange={(e) => {
          const file = e.target.files?.[0];
          e.target.value = "";
          if (file) void add(file);
        }} />
      </label>
      {problem ? <p role="alert" className="problem">{problem}</p>
        : <p role="status" className="hint">{adding ? `Adding ${adding}` : "PDF, TXT or MD, under 10 MB."}</p>}
    </section>
  );
}

export function Project({ id }: { id: string }) {
  const { state } = useApp();
  const { problem, attempt } = useAttempt();
  const [project, setProject] = useState<ProjectView>();
  const [missing, setMissing] = useState(false);
  const load = useCallback(async () => {
    const found = await attempt(() => api.project(id).catch((error) => {
      if (!(error instanceof Problem && error.status === 404)) throw error;
      setMissing(true);
    }));
    if (found) setProject(found);
  }, [id, attempt]);
  useEffect(() => void load(), [load, state.vault]);

  if (missing) return <div className="talk"><h1>This project does not exist, or was deleted.</h1></div>;
  if (!project) return problem ? <div className="talk"><p role="alert" className="problem">{problem}</p></div> : null;
  return (
    <div className="sheet">
      <div className="sheet-top">
        <h1>{project.name}</h1>
        <p>Every chat in this project starts with what is on this page.</p>
        <div>
          <Link to={`/?project=${id}`} className="new-chat">New chat in this project</Link>
          <ProjectMenu project={project} onChanged={load} />
        </div>
      </div>
      <div className="sheet-parts">
        <div className="wide">
          <SavedText label="Instructions" rows={5} first={project.instructions} save={(instructions) => api.changeProject(id, { instructions })}
            placeholder="How should replies sound, and what should they always take into account?" />
          <SavedText label="Notes" rows={4} first={project.notes} save={(notes) => api.changeProject(id, { notes })}
            placeholder="Anything worth keeping in view" />
        </div>
        <div>
          <Files first={project.files} projectId={id} onChanged={load} />
          <MemoryList first={project.memories} projectId={id} />
          <section>
            <h2>Chats</h2>
            {project.chats.length === 0 && <p className="hint">No chats in this project yet.</p>}
            {project.chats.map((c) => <Link key={c.id} to={`/chat/${c.id}`} className="row"><span>{c.title || "New chat"}</span></Link>)}
          </section>
        </div>
      </div>
    </div>
  );
}
