/** Unsent text, kept in this browser per person and chat. */

const key = (person: string, place: string) => `draft:${person}:${place}`;

export const readDraft = (person: string, place: string) => localStorage.getItem(key(person, place)) ?? "";

export function saveDraft(person: string, place: string, text: string) {
  try {
    if (text) localStorage.setItem(key(person, place), text);
    else localStorage.removeItem(key(person, place));
  } catch {
    // The browser's storage is full or closed: the text is still in the box
  }
}

/** On log out nothing of this person stays behind in the browser. */
export function forgetDrafts(person: string) {
  Object.keys(localStorage)
    .filter((k) => k.startsWith(key(person, "")))
    .forEach((k) => localStorage.removeItem(k));
}
