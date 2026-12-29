import type { Ref } from "react";
import { useApp } from "../app-context";
import { Link } from "../route";
import { CreditSun } from "./CreditSun";
import { Logo } from "./Scene";

const TINTS = ["f-coral", "f-leaf", "f-sun"];

export function Sidebar({ path, open, onClose, ref }: { path: string; open: boolean; onClose: () => void; ref?: Ref<HTMLElement> }) {
  const { state } = useApp();
  const here = (to: string) => ({ to, onGo: onClose, "aria-current": path === to ? ("page" as const) : undefined });
  return (
    <nav ref={ref} id="side" className="side" data-open={open} aria-label="Chats and projects" tabIndex={-1}>
      <div className="side-top">
        <Logo />
        <button type="button" className="pill menu-only" onClick={onClose}>Close</button>
      </div>
      <Link to="/" onGo={onClose} className="new-chat">New chat</Link>
      <div className="side-lists">
        <section>
          <h2>Projects</h2>
          {state.projects.map((p, i) => (
            <Link key={p.id} {...here(`/project/${p.id}`)} className="row">
              <svg width="18" height="22" viewBox="0 0 18 22" aria-hidden="true">
                <path d="M9 1C16 6 18 13 9 21C0 13 2 6 9 1Z" className={TINTS[i % TINTS.length]} />
              </svg>
              <span>{p.name}</span>
            </Link>
          ))}
        </section>
        <section>
          <h2>Recent chats</h2>
          {state.chats.length === 0 && <p>Your chats will be listed here.</p>}
          {state.chats.map((c) => (
            <Link key={c.id} {...here(`/chat/${c.id}`)} className="row"><span>{c.title || "New chat"}</span></Link>
          ))}
        </section>
      </div>
      <div className="side-foot">
        <Link {...here("/about")} className="row strong"><span>About you</span></Link>
        {state.credit && <CreditSun credit={state.credit} />}
      </div>
    </nav>
  );
}
