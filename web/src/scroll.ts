import { useCallback, useEffect, useRef, useState } from "react";

const NEAR = 80;
const end = () => document.documentElement.scrollHeight;
const atEnd = () => window.innerHeight + window.scrollY >= end() - NEAR;

/** Keeps the page at its end while it grows, unless the person has scrolled up to read. */
export function useStayAtEnd(...changed: [unknown, unknown]) {
  const [staying, setStaying] = useState(true);
  const stay = useRef(true);
  const before = useRef(0);
  const set = useCallback((value: boolean) => {
    stay.current = value;
    setStaying(value);
  }, []);
  useEffect(() => {
    before.current = window.scrollY;
    const onScroll = () => {
      if (atEnd()) set(true);
      else if (window.scrollY < before.current - 2) set(false);
      before.current = window.scrollY;
    };
    addEventListener("scroll", onScroll, { passive: true });
    return () => removeEventListener("scroll", onScroll);
  }, [set]);
  useEffect(() => {
    if (stay.current) window.scrollTo(0, end());
  }, changed); // eslint-disable-line
  const goToEnd = useCallback(() => {
    set(true);
    window.scrollTo(0, end());
  }, [set]);
  return { staying, goToEnd };
}
