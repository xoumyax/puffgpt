import { useEffect, useState } from "react";
import { api, type Profile } from "../api";
import { useApp, useAttempt } from "../app-context";
import { MemoryList } from "../components/MemoryList";
import { SavedText } from "../components/SavedText";
import { forgetDrafts } from "../drafts";

export function About() {
  const { state, go, refresh } = useApp();
  const { problem, attempt } = useAttempt();
  const [profile, setProfile] = useState<Profile>();
  useEffect(() => void attempt(api.profile).then((found) => found && setProfile(found)), [attempt, state.vault]);

  const leave = async (act: () => Promise<unknown>) => {
    if (!(await attempt(act))) return;
    forgetDrafts(state.person.id);
    go("/");
    await refresh();
  };
  return (
    <div className="sheet">
      <div className="sheet-top">
        <h1>About you</h1>
        <p>Only these basics are shared with every chat and project. Project details stay in their project.</p>
      </div>
      {profile && (
        <div className="sheet-parts">
          <div className="wide">
            <SavedText label="Instructions" rows={5} first={profile.instructions} save={(instructions) => api.changeProfile({ instructions })}
              placeholder="How should replies sound, and what should they always take into account?" />
            <SavedText label="Notes" rows={4} first={profile.notes} save={(notes) => api.changeProfile({ notes })}
              placeholder="Anything worth keeping in view" />
          </div>
          <div>
            <MemoryList first={profile.facts} projectId={null} />
          </div>
        </div>
      )}
      <section className="account">
        <h2>Account</h2>
        <p>{`You are logged in as ${state.person.name}.`}</p>
        {problem && <p role="alert" className="problem">{problem}</p>}
        <div>
          <button type="button" className="pill strong" onClick={() => leave(api.logOut)}>Log out</button>
          <button type="button" className="pill strong" onClick={() => leave(api.logOutEverywhere)}>Log out everywhere</button>
        </div>
      </section>
    </div>
  );
}
