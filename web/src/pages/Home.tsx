import { useApp } from "../app-context";
import { Composer } from "../components/Composer";

const STARTERS = [
  { name: "Polish an email", text: "Polish this email. Keep it short and friendly:\n\n" },
  { name: "Draft an SOP", text: "Help me draft a statement of purpose for " },
  { name: "Tighten a resume", text: "Tighten this resume to one page:\n\n" },
  { name: "Outline a proposal", text: "Outline a proposal for " },
];

export function Home({ projectId }: { projectId: string | null }) {
  const { state, go, refresh } = useApp();
  const project = state.projects.find((p) => p.id === projectId);
  return (
    <div className="home">
      <div className="hello">
        <h1>What are you working on?</h1>
        {project && <p>This chat will be part of {project.name}.</p>}
      </div>
      <Composer key={project?.id ?? "new"} chat={null} projectId={project?.id} files={[]} starters={STARTERS} onSent={(id) => {
        go(`/chat/${id}`);
        void refresh();
      }} />
    </div>
  );
}
