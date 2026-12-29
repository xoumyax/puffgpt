import { useState, type FormEvent } from "react";
import { api, Problem } from "../api";
import { Field } from "../components/Field";

const SHORTEST = 12;
type Wrong = { name?: string; password?: string; code?: string; other?: string };

/** Which field the server's answer is about. */
function place({ status, message }: Problem): Wrong {
  if (status === 403) return message.includes("code") ? { code: message } : { other: message };
  if (status === 409) return { name: message };
  if (status === 422) return message.includes("name") ? { name: message } : { password: message };
  return { other: message };
}

export function SignUp({ onIn, onLogIn }: { onIn: () => void; onLogIn: () => void }) {
  const [name, setName] = useState("");
  const [password, setPassword] = useState("");
  const [code, setCode] = useState("");
  const [wrong, setWrong] = useState<Wrong>({});
  const [busy, setBusy] = useState(false);
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (password.length < SHORTEST) return setWrong({ password: `Use at least ${SHORTEST} characters.` });
    setBusy(true);
    setWrong({});
    try {
      await api.signUp(name, password, code);
      onIn();
    } catch (error) {
      setWrong(place(error as Problem));
    } finally {
      setBusy(false);
    }
  };
  return (
    <form className="door" onSubmit={submit} noValidate>
      <h1>Sign up</h1>
      <Field label="Name" autoComplete="username" autoCapitalize="none" value={name} error={wrong.name} onChange={(e) => setName(e.target.value)} />
      <Field label="Password" type="password" autoComplete="new-password" value={password} error={wrong.password}
        onChange={(e) => setPassword(e.target.value)} />
      <Field label="Sign-up code" autoComplete="off" autoCapitalize="characters" value={code} error={wrong.code} onChange={(e) => setCode(e.target.value)} />
      <p className="hint">A password needs {SHORTEST} characters or more. The code comes from the Mac that runs Puffgpt.</p>
      {wrong.other && <p role="alert" className="problem">{wrong.other}</p>}
      <button type="submit" className="send" disabled={busy}>Sign up</button>
      <button type="button" className="quiet" onClick={onLogIn}>Log in instead</button>
    </form>
  );
}
