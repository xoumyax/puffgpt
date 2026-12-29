import { useEffect, useState } from "react";

type Theme = "light" | "dark";
const system = () => window.matchMedia("(prefers-color-scheme: dark)");
const picked = () => localStorage.getItem("theme") as Theme | null;
const current = (): Theme => picked() ?? (system().matches ? "dark" : "light");

/** Follows the system until someone picks a theme on this browser. */
export function useTheme(): [Theme, () => void] {
  const [theme, setTheme] = useState(current);
  useEffect(() => {
    document.documentElement.dataset.theme = theme;
  }, [theme]);
  useEffect(() => {
    const query = system(), update = () => setTheme(current());
    query.addEventListener("change", update);
    return () => query.removeEventListener("change", update);
  }, []);
  return [
    theme,
    () => {
      const other = theme === "dark" ? "light" : "dark";
      localStorage.setItem("theme", other);
      setTheme(other);
    },
  ];
}
