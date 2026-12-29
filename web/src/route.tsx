import { useEffect, useState, type AnchorHTMLAttributes } from "react";
import { useApp } from "./app-context";

export function usePath(): [string, (path: string) => void] {
  const [path, setPath] = useState(location.pathname + location.search);
  useEffect(() => {
    const update = () => setPath(location.pathname + location.search);
    addEventListener("popstate", update);
    return () => removeEventListener("popstate", update);
  }, []);
  return [
    path,
    (to) => {
      if (to !== location.pathname + location.search) history.pushState(null, "", to);
      setPath(to);
      window.scrollTo(0, 0);
    },
  ];
}

/** A real link, so it can also be opened in a new tab. */
export function Link({ to, onGo, ...rest }: { to: string; onGo?: () => void } & AnchorHTMLAttributes<HTMLAnchorElement>) {
  const { go } = useApp();
  return (
    <a
      {...rest}
      href={to}
      onClick={(e) => {
        if (e.metaKey || e.ctrlKey || e.shiftKey || e.button) return;
        e.preventDefault();
        onGo?.();
        go(to);
      }}
    />
  );
}
