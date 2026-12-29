import { useState, type FormEvent } from "react";
import { api, Problem } from "../api";
import { Field } from "../components/Field";

export function Login({ onIn, onSignUp }: { onIn: () => void; onSignUp?: () => void }) {
  const [name, setName] = useState("");
  const [password, setPassword] = useState("");
  const [problem, setProblem] = useState("");
  const [busy, setBusy] = useState(false);
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setProblem("");
    try {
      await api.logIn(name, password);
      onIn();
    } catch (error) {
      setProblem((error as Problem).message);
    } finally {
      setBusy(false);
    }
  };
  return (
    <form className="door" onSubmit={submit} noValidate>
      <h1>Log in</h1>
      <Field label="Name" autoComplete="username" autoCapitalize="none" value={name} onChange={(e) => setName(e.target.value)} />
      <Field label="Password" type="password" autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} />
      {problem && <p role="alert" className="problem">{problem}</p>}
      <button type="submit" className="send" disabled={busy}>Log in</button>
      {onSignUp && <button type="button" className="quiet" onClick={onSignUp}>Sign up with a code</button>}
    </form>
  );
}
