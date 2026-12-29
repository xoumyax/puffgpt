"""Two accounts, sign-up codes, sessions, and a brake on guessing.

Everything is in accounts.json on the internal disk. The command line changes it while the
server runs, so it is read again whenever it changes, and changed only under a file lock.
"""

from __future__ import annotations

import fcntl
import hashlib
import hmac
import json
import math
import os
import secrets
import threading
import time
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

MOST_PEOPLE = 2
SESSION_SECONDS = 30 * 86400
CODE_SECONDS = 86400
CODE_LETTERS = "ABCDEFGHJKMNPQRSTVWXYZ23456789"  # nothing that looks like something else
SHORTEST, LONGEST = 12, 200
FREE_TRIES, TRY_EVERY = 5, 10
ALL_FREE, ALL_EVERY = 30, 1  # for everyone who guesses, whatever names they use
FORGET = 3600  # seconds without a try
DEVICE_SECONDS = 365 * 86400

NO_MATCH = "That name and password do not match."
BAD_CODE = "That sign-up code is wrong, used or expired."


@dataclass(frozen=True)
class Person:
    id: str
    name: str
    generation: int


class Refused(Exception):
    """str() is the message to show, status the HTTP code."""

    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status


class TooSoon(Exception):
    def __init__(self, seconds: int) -> None:
        super().__init__(f"Too many tries. Wait {seconds} seconds." if seconds != 1 else "Too many tries. Wait 1 second.")
        self.seconds = seconds


def _code_hash(code: str) -> str:
    return hashlib.sha256("".join(c for c in code.upper() if c.isalnum()).encode()).hexdigest()


def _same(name: str) -> str:
    return " ".join(name.split()).casefold()


class Accounts:
    def __init__(self, path: Path, secret: str, clock: Callable[[], float] = time.time) -> None:
        self.path = path
        self._secret = secret.encode()
        self._clock = clock
        self._hasher = PasswordHasher()
        # Checked for unknown names too, so a wrong name takes as long as a wrong password
        self._nobody = self._hasher.hash(secrets.token_hex(16))
        self._hashing = threading.Lock()  # each check takes 64 MB, so one at a time
        self._tries: dict[tuple, tuple[int, float]] = {}
        self._trying = threading.Lock()
        self._seen: tuple[tuple, dict] | None = None

    # The file

    def _data(self) -> dict:
        try:
            facts = self.path.stat()
        except FileNotFoundError:
            return {"people": [], "codes": []}
        mark = (facts.st_mtime_ns, facts.st_ino, facts.st_size)
        if self._seen is None or self._seen[0] != mark:
            self._seen = (mark, json.loads(self.path.read_text(encoding="utf-8")))
        return self._seen[1]

    @contextmanager
    def _change(self) -> Iterator[dict]:
        """A private copy to change. It is written back only if nothing goes wrong."""
        with open(self.path.with_name(self.path.name + ".lock"), "w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            data = json.loads(json.dumps(self._data()))
            data["codes"] = [c for c in data["codes"] if c["until"] > self._clock()]
            yield data
            draft = self.path.with_name(self.path.name + ".new")
            draft.unlink(missing_ok=True)
            with os.fdopen(os.open(draft, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2)
                f.flush()
                os.fsync(f.fileno())
            os.replace(draft, self.path)

    def _find(self, data: dict, name: str) -> dict | None:
        return next((p for p in data["people"] if _same(p["name"]) == _same(name)), None)

    @staticmethod
    def _person(row: dict) -> Person:
        return Person(row["id"], row["name"], row["generation"])

    @property
    def people(self) -> list[Person]:
        return [self._person(p) for p in self._data()["people"]]

    def has(self, name: str) -> bool:
        return self._find(self._data(), name) is not None

    @property
    def is_open(self) -> bool:
        return len(self.people) < MOST_PEOPLE

    # The brake

    def _try(self, *limits: tuple[tuple, int, int]) -> None:
        """Counts a try before it is checked, so many at once cannot slip through.

        Each limit is who it is for, how many tries are free, and the seconds between tries after that.
        """
        with self._trying:
            now = self._clock()
            self._tries = {who: seen for who, seen in self._tries.items() if now - seen[1] < FORGET}
            wait = 0.0
            for who, free, every in limits:
                count, last = self._tries.get(who, (0, 0.0))
                if count >= free:
                    wait = max(wait, every - (now - last))
            if wait > 0:
                raise TooSoon(math.ceil(wait))
            for who, _, _ in limits:
                self._tries[who] = (self._tries.get(who, (0, 0.0))[0] + 1, now)

    def _passed(self, who: tuple) -> None:
        with self._trying:
            self._tries.pop(who, None)

    # Signing up and logging in

    def new_code(self) -> str | None:
        """A code that works once, within 24 hours. None when both accounts exist."""
        with self._change() as data:
            if len(data["people"]) >= MOST_PEOPLE:
                return None
            letters = "".join(secrets.choice(CODE_LETTERS) for _ in range(10))
            data["codes"].append({"hash": _code_hash(letters), "until": self._clock() + CODE_SECONDS})
        return f"{letters[:5]}-{letters[5:]}"

    def _hash(self, password: str) -> str:
        if len(password) < SHORTEST:
            raise Refused(422, f"Use at least {SHORTEST} characters.")
        if len(password) > LONGEST:
            raise Refused(422, f"Use at most {LONGEST} characters.")
        with self._hashing:
            return self._hasher.hash(password)

    def sign_up(self, name: str, password: str, code: str) -> Person:
        name = " ".join(name.split())
        if len(self._data()["people"]) >= MOST_PEOPLE:
            raise Refused(403, "Sign-up is closed.")
        if not 1 <= len(name) <= 40 or not name.isprintable():
            raise Refused(422, "Choose a name of 1 to 40 characters.")
        wanted = _code_hash(code)
        if not any(hmac.compare_digest(c["hash"], wanted) and c["until"] > self._clock() for c in self._data()["codes"]):
            # Only wrong codes are counted: a code is far too long to guess in a day, and a right one must not wait
            self._try((("code",), FREE_TRIES, TRY_EVERY))
            raise Refused(403, BAD_CODE)
        hashed = self._hash(password)
        with self._change() as data:  # check again: someone else may have been quicker
            if len(data["people"]) >= MOST_PEOPLE:
                raise Refused(403, "Sign-up is closed.")
            if wanted not in [c["hash"] for c in data["codes"]]:
                raise Refused(403, BAD_CODE)
            if self._find(data, name):
                raise Refused(409, "That name is taken.")
            row = {"id": uuid.uuid4().hex, "name": name, "hash": hashed, "generation": 1}
            data["people"].append(row)
            data["codes"] = [c for c in data["codes"] if c["hash"] != wanted]
        return self._person(row)

    def device(self, person: Person) -> str:
        """Marks a browser that this person has used. It opens nothing: it only keeps strangers' guesses from counting here."""
        return f"{person.id}.{self._sign('device:' + person.id)}"

    def _knows(self, device: str | None, id: str) -> bool:
        return hmac.compare_digest((device or "").encode("utf-8", "replace"), f"{id}.{self._sign('device:' + id)}".encode())

    def log_in(self, name: str, password: str, device: str | None = None) -> Person:
        row = self._find(self._data(), name)
        # A new password changes the generation, so it also ends the waiting. Names nobody has are counted the same way.
        made = row["generation"] if row else 1
        if row and self._knows(device, row["id"]):
            who = ("device", row["id"], made)
            self._try((who, FREE_TRIES, TRY_EVERY))
        else:
            who = ("name", _same(name), made)
            self._try((who, FREE_TRIES, TRY_EVERY), (("anyone",), ALL_FREE, ALL_EVERY))
        with self._hashing:
            try:
                self._hasher.verify(row["hash"] if row else self._nobody, password[: LONGEST + 1])
            except (VerificationError, InvalidHashError):
                row = None
        if not row:
            raise Refused(401, NO_MATCH)
        self._passed(who)
        return self._person(row)

    def reset_password(self, name: str, password: str) -> None:
        if not self._find(self._data(), name):
            raise Refused(404, "Nobody has that name.")
        hashed = self._hash(password)
        with self._change() as data:
            row = self._find(data, name)
            row["hash"] = hashed
            row["generation"] += 1

    # Sessions

    def _sign(self, text: str) -> str:
        return hmac.new(self._secret, text.encode(), hashlib.sha256).hexdigest()

    def session(self, person: Person) -> str:
        text = f"{person.id}.{person.generation}.{int(self._clock())}"
        return f"{text}.{self._sign(text)}"

    def read(self, token: str | None) -> Person | None:
        """Whose session this is, or None."""
        text, _, signature = (token or "").rpartition(".")
        if not text or not hmac.compare_digest(signature.encode("utf-8", "replace"), self._sign(text).encode()):
            return None
        id, generation, made = text.split(".")
        if self._clock() - int(made) > SESSION_SECONDS:
            return None
        return next((p for p in self.people if p.id == id and p.generation == int(generation)), None)

    def log_out_everywhere(self, id: str) -> None:
        with self._change() as data:
            for row in data["people"]:
                if row["id"] == id:
                    row["generation"] += 1
