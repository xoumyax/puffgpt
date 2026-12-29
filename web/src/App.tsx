import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api, Problem, type State } from "./api";
import { Puffgpt } from "./app-context";
import { Hills, Logo, Scene } from "./components/Scene";
import { Sidebar } from "./components/Sidebar";
import { Chat } from "./pages/Chat";
import { Home } from "./pages/Home";
import { Login } from "./pages/Login";
import { SignUp } from "./pages/SignUp";
import { usePath } from "./route";
import { useTheme } from "./theme";

const TRY_AGAIN = 5000;

export function App() {
  const [state, setState] = useState<State | null>(null);
  const [door, setDoor] = useState<{ open: boolean } | null>(null); // someone has to log in first
  const [signingUp, setSigningUp] = useState(false);
  const [trouble, setTrouble] = useState("");
  const [menu, setMenu] = useState(false);
  const [path, go] = usePath();
  const [theme, toggleTheme] = useTheme();
  const menuButton = useRef<HTMLButtonElement>(null);
  const side = useRef<HTMLElement>(null);

  const refresh = useCallback(async () => {
    try {
      const found = await api.state();
      setState(found);
      setDoor(null);
      setTrouble(found.vault ? "" : "Vault is disconnected. Plug it back in to go on. What you write stays here.");
    } catch (error) {
      if (!(error instanceof Problem)) throw error;
      if (error.status === 401) {
        setState(null);
        setDoor({ open: error.open });
        setTrouble("");
      } else setTrouble(`${error.message} Trying again.`);
    }
  }, []);
  const signedOut = useCallback(() => {
    setState(null);
    setDoor({ open: false });
  }, []);

  useEffect(() => void refresh(), [refresh]);
  useEffect(() => {
    if (!trouble) return;
    const timer = setInterval(refresh, TRY_AGAIN);
    return () => clearInterval(timer);
  }, [trouble, refresh]);
  useEffect(() => {
    // The other person may have spent credit meanwhile, or this one may have used another device
    const look = () => document.visibilityState === "visible" && !door && void refresh();
    document.addEventListener("visibilitychange", look);
    return () => document.removeEventListener("visibilitychange", look);
  }, [door, refresh]);

  const closeMenu = useCallback(() => setMenu(false), []);
  useEffect(() => {
    if (!menu) return;
    side.current?.focus();
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== "Escape") return;
      setMenu(false);
      menuButton.current?.focus();
    };
    addEventListener("keydown", onKey);
    return () => removeEventListener("keydown", onKey);
  }, [menu]);

  const [address, query] = path.split("?");
  const [, page, id] = address.split("/");
  const isHome = !["chat", "project", "about"].includes(page);
  const title = page === "chat" ? state?.chats.find((c) => c.id === id)?.title : "";
  useEffect(() => {
    document.title = title ? `${title} - Puffgpt` : "Puffgpt";
  }, [title]);

  const app = useMemo(() => state && { state, refresh, go, signedOut }, [state, refresh, signedOut]); // eslint-disable-line
  const themeButton = <button type="button" className="pill" onClick={toggleTheme}>{theme === "dark" ? "Light mode" : "Dark mode"}</button>;
  const banner = trouble && <p role="status" className="banner">{trouble}</p>;

  if (!app)
    return (
      <main className="outside">
        <Scene />
        <header><Logo />{themeButton}</header>
        {banner}
        {door && (signingUp
          ? <SignUp onIn={refresh} onLogIn={() => setSigningUp(false)} />
          : <Login onIn={refresh} onSignUp={door.open ? () => setSigningUp(true) : undefined} />)}
      </main>
    );
  return (
    <Puffgpt.Provider value={app}>
      <div className="app">
        <Sidebar ref={side} path={address} open={menu} onClose={closeMenu} />
        <main className="page">
          {isHome ? <Scene /> : page !== "chat" && <Hills />}
          <header>
            <button ref={menuButton} type="button" className="pill menu-only" aria-expanded={menu} aria-controls="side" onClick={() => setMenu(!menu)}>
              Menu
            </button>
            <span className="page-name">{title}</span>
            {themeButton}
          </header>
          {banner}
          {isHome && <Home projectId={new URLSearchParams(query).get("project")} />}
          {page === "chat" && <Chat key={id} id={id} />}
        </main>
      </div>
    </Puffgpt.Provider>
  );
}
