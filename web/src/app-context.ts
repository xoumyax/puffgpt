import { createContext, useCallback, useContext, useState } from "react";
import { Problem, type State } from "./api";

export type AppContext = {
  state: State;
  refresh: () => Promise<void>;
  go: (path: string) => void;
  signedOut: () => void;
};

export const Puffgpt = createContext<AppContext | null>(null);

export function useApp(): AppContext {
  const app = useContext(Puffgpt);
  if (!app) throw new Error("useApp needs the app around it");
  return app;
}

/** Runs something that may fail, and keeps the words to show if it does. */
export function useAttempt() {
  const { signedOut } = useApp();
  const [problem, setProblem] = useState("");
  const attempt = useCallback(
    async <T,>(act: () => Promise<T>): Promise<T | undefined> => {
      setProblem("");
      try {
        return await act();
      } catch (error) {
        if (!(error instanceof Problem)) throw error;
        if (error.status === 401) signedOut();
        else setProblem(error.message);
      }
    },
    [signedOut],
  );
  return { problem, setProblem, attempt };
}
