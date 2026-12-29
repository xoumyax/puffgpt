import type { Model } from "../api";

export function ModelPicker({ models, picked, onPick }: { models: Model[]; picked: string; onPick: (slug: string) => void }) {
  const makers = [...new Set(models.map((m) => m.maker))];
  return (
    <div className="models" id="models">
      {makers.map((maker) => (
        <div key={maker} role="group" aria-label={maker}>
          <span aria-hidden="true">{maker}</span>
          {models.filter((m) => m.maker === maker).map((m) => (
            <button key={m.slug} type="button" className="choice" aria-pressed={m.slug === picked} onClick={() => onPick(m.slug)}>
              {m.name}
            </button>
          ))}
        </div>
      ))}
    </div>
  );
}
