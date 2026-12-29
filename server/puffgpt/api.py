"""The web server: who may come in, and what each address does."""

from __future__ import annotations

import asyncio
import json
import logging
import time
import uuid
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import asdict, dataclass
from pathlib import Path
from sqlite3 import Row
from typing import Annotated, Literal

import httpx
from fastapi import Depends, FastAPI, File, Form, Request, Response, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, StringConstraints
from starlette.datastructures import Headers, MutableHeaders
from starlette.exceptions import HTTPException
from starlette.formparsers import MultiPartParser

from .auth import DEVICE_SECONDS, SESSION_SECONDS, Accounts, Person, Refused, TooSoon
from .catalog import Catalog
from .config import Settings, load_models, where
from .context import Context
from .files import MAX_BYTES, BadFile, Files, Parser
from .gateway import Gateway, GatewayError
from .keypool import KeyPool
from .memory import Memory
from .retrieval import Embedder, Retrieval
from .runner import WHOLE_PART, Busy, CannotRepeat, Runner
from .search import WebSearch
from .store import Store, VaultMissing

log = logging.getLogger(__name__)

COOKIE = "puffgpt"
DEVICE = "puffgpt-device"  # only says that this browser has logged in before
SMALL_BODY = 1024 * 1024
LARGE_BODY = MAX_BYTES + 1024 * 1024  # a file and its form
HEARTBEAT = 15
WENT_WRONG = "Something went wrong on this Mac. Try again."
SAFE_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; font-src 'self'; "
        "connect-src 'self'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'"),
    "X-Frame-Options": "DENY",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cross-Origin-Opener-Policy": "same-origin",
}

# Uploads stay in memory: the usual temporary file would land on the internal disk
MultiPartParser.spool_max_size = LARGE_BODY


@dataclass
class Parts:
    store: Store
    accounts: Accounts
    pool: KeyPool
    catalog: Catalog
    files: Files
    embedder: Embedder
    runner: Runner
    memory: Memory
    http: httpx.AsyncClient


class TooLarge(HTTPException):
    def __init__(self) -> None:
        super().__init__(413, "That is too large. Choose a file under 10 MB.")


class Missing(HTTPException):
    """Used alike for things that do not exist and things that belong to the other person."""

    def __init__(self) -> None:
        super().__init__(404, "Not found.")


def limited(receive: Callable, most: int) -> Callable:
    taken = 0

    async def counted() -> dict:
        nonlocal taken
        message = await receive()
        taken += len(message.get("body", b""))
        if taken > most:
            raise TooLarge
        return message

    return counted


class Gate:
    """Everything passes here first. Whatever is not listed as open needs a session."""

    def __init__(self, app: Callable, accounts: Accounts, origins: set[str], page: Path) -> None:
        self._app, self._accounts, self._origins, self._page = app, accounts, origins, page

    async def __call__(self, scope: dict, receive: Callable, send: Callable) -> None:
        if scope["type"] != "http":
            if scope["type"] == "lifespan":
                await self._app(scope, receive, send)
            return
        path, method, headers = scope["path"], scope["method"], Headers(scope=scope)
        started = False

        async def safe_send(message: dict) -> None:
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
                out = MutableHeaders(scope=message)
                for name, value in SAFE_HEADERS.items():
                    out[name] = value
                out["Cache-Control"] = "public, max-age=31536000, immutable" if path.startswith("/assets/") else "no-store"
            await send(message)

        try:
            answer = self._stop(scope, path, method, headers)
            if answer:
                await answer(scope, receive, safe_send)
                return
            most = LARGE_BODY if path == "/api/files" or path.endswith("/messages") else SMALL_BODY
            length = headers.get("content-length", "0")
            if not length.isdigit() or int(length) > most:
                await _problem(413, TooLarge().detail)(scope, receive, safe_send)
                return
            await self._app(scope, limited(receive, most), safe_send)
        except Exception as error:
            log.error("%s %s failed: %s at %s", method, _route(scope), type(error).__name__, where(error))
            if not started:
                await _problem(500, WENT_WRONG)(scope, receive, safe_send)

    def _stop(self, scope: dict, path: str, method: str, headers: Headers) -> Response | None:
        """The answer for a request that may not go further."""
        origin = headers.get("origin")
        if method not in ("GET", "HEAD") and origin is not None and origin not in self._origins:
            return _problem(403, "This request came from another site.")
        person = self._accounts.read(Request(scope).cookies.get(COOKIE))
        scope.setdefault("state", {})["person"] = person
        if person or (method, path) in (("POST", "/api/login"), ("POST", "/api/signup")):
            return None
        if method in ("GET", "HEAD") and path.startswith("/assets/"):
            return None  # the page's own code and fonts, the same for everyone
        if method == "GET" and path != "/api" and not path.startswith("/api/"):
            return _page(self._page, 401)
        return _problem(401, "Log in first.", open=self._accounts.is_open)


def _problem(status: int, words: str, **more: object) -> JSONResponse:
    return JSONResponse({"error": words, **more}, status)


def _route(scope: dict) -> str:
    return getattr(scope.get("route"), "path", "a request")


def _page(folder: Path, status: int = 200) -> Response:
    index = folder / "index.html"
    if not index.is_file():
        return PlainTextResponse("The page has not been built yet. Run: cd web && pnpm install && pnpm build", 503)
    return FileResponse(index, status, media_type="text/html")


async def with_heartbeat(events: AsyncIterator[tuple[int, dict]], seconds: float) -> AsyncIterator[str]:
    """Server-sent events, with a comment now and then so nothing in between closes the line."""
    waiting: asyncio.Future | None = None
    try:
        while True:
            waiting = waiting or asyncio.ensure_future(anext(events))
            done, _ = await asyncio.wait([waiting], timeout=seconds)
            if not done:
                yield ": still here\n\n"
                continue
            try:
                n, event = waiting.result()
            except StopAsyncIteration:
                return
            waiting = None
            yield f"id: {n}\ndata: {json.dumps(event)}\n\n"
    finally:
        if waiting:
            waiting.cancel()


# What requests may hold

class Body(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
Long = Annotated[str, StringConstraints(max_length=20_000)]
Id = Annotated[str, StringConstraints(max_length=64)]


class LogIn(Body):
    name: Annotated[str, StringConstraints(max_length=200)]
    password: Annotated[str, StringConstraints(max_length=1000)]


class SignUp(LogIn):
    code: Annotated[str, StringConstraints(max_length=100)]


class NewChat(Body):
    project_id: Id | None = None


class ChatChange(Body):
    title: Name = None
    project_id: Id | None = None
    model: Id = None
    effort: Literal["low", "medium", "high"] = None
    web: bool = None
    results: Literal[10, 25, 50] = None


class NewMessage(Body):
    text: str
    file_ids: list[Id] = []


class ReadWhole(Body):
    file_id: Id
    question: Annotated[str, StringConstraints(max_length=48_000)] = ""


class NewProject(Body):
    name: Name


class ProjectChange(Body):
    name: Name = None
    instructions: Long = None
    notes: Long = None


class ProfileChange(Body):
    instructions: Long = None
    notes: Long = None


class NewMemory(Body):
    project_id: Id | None = None
    text: Long


class MemoryChange(Body):
    text: Long


def _me(request: Request) -> Person:
    return request.state.person


Me = Annotated[Person, Depends(_me)]


def create_app(
    settings: Settings, *, gateway: Gateway | None = None, http: httpx.AsyncClient | None = None,
    clock: Callable[[], float] = time.time,
) -> FastAPI:
    models = load_models(Path(__file__).parents[1] / "models.toml")
    page = settings.repo / "web/dist"
    http = http or httpx.AsyncClient(limits=httpx.Limits(max_connections=40))
    store = Store.open(settings.data, settings.mount)
    accounts = Accounts(settings.accounts, settings.session_secret, clock)
    gateway = gateway or Gateway(settings.base_url, http)
    pool = KeyPool(store, settings.keys, clock)
    catalog = Catalog(store, gateway, pool)
    files = Files(store, Parser.default(settings.repo))
    embedder = Embedder()
    retrieval = Retrieval(store, embedder)
    runner = Runner(store, gateway, pool, models, catalog, files, Context(store, retrieval),
                    WebSearch(settings.langsearch_key, http, retrieval), clock=clock)
    memory = Memory(store, runner)
    runner.summarise = memory.summarise
    parts = Parts(store, accounts, pool, catalog, files, embedder, runner, memory, http)

    async def first_look() -> None:
        try:
            await catalog.refresh()
        except VaultMissing:
            pass

    @asynccontextmanager
    async def life(_: FastAPI) -> AsyncIterator[None]:
        runner.recover()
        files.resume()
        beside = [asyncio.create_task(job()) for job in (first_look, *app.state.beside)]
        yield
        for task in beside:
            task.cancel()
        await asyncio.wait(beside)
        await runner.close()
        await files.close()
        await http.aclose()
        store.close()

    app = FastAPI(lifespan=life, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.parts = parts
    app.state.beside = []  # jobs that run for as long as the server does
    app.add_middleware(
        Gate, accounts=accounts, page=page,
        origins={f"http://localhost:{settings.port}", f"http://127.0.0.1:{settings.port}"}
        | ({f"https://{settings.ngrok_domain}"} if settings.ngrok_domain else set()))

    # Problems, in words

    def says(kind: type[Exception], status: int, words: str | None = None) -> None:
        app.add_exception_handler(kind, lambda _, error: _problem(status, words or str(error)))

    says(RequestValidationError, 422, "That request was not understood.")
    says(VaultMissing, 503)
    says(BadFile, 422)
    says(Busy, 409, "This chat is still answering. Your message was not sent.")
    says(CannotRepeat, 409, "Only the last unfinished reply can be continued.")
    says(GatewayError, 502, "TAMU is not answering right now. Try again in a moment.")
    app.add_exception_handler(HTTPException, lambda _, e: _problem(e.status_code, "Not found." if e.status_code == 404 else e.detail))
    app.add_exception_handler(Refused, lambda _, e: _problem(e.status, str(e)))

    @app.exception_handler(TooSoon)
    async def too_soon(_: Request, error: TooSoon) -> Response:
        answer = _problem(429, str(error))
        answer.headers["Retry-After"] = str(error.seconds)
        return answer

    # Whose is it

    def mine(table: Literal["chat", "project", "file"], id: str | None, me: Person) -> Row:
        rows = store.rows(f"select * from {table} where id=? and user_id=?", (id, me.id))
        if not rows:
            raise Missing
        return rows[0]

    def my_message(id: str, me: Person) -> None:
        if not store.rows("select 1 from message m join chat c on c.id=m.chat_id where m.id=? and c.user_id=?", (id, me.id)):
            raise Missing

    def my_turn(id: str, me: Person):
        turn = runner.turn(id)
        if not turn or turn.user_id != me.id:
            raise Missing
        return turn

    # How things look to the page

    def chat_view(chat: Row) -> dict:
        return {k: chat[k] for k in ("id", "title", "project_id", "model", "effort", "results", "updated")} | {
            "web": bool(chat["web"]), "running": runner.active(chat["id"]) is not None}

    def file_view(file: Row) -> dict:
        return {k: file[k] for k in ("id", "name", "kind", "bytes", "tokens", "status", "note")} | {
            "searched": bool(file["searched"])}

    def memory_view(row: Row) -> dict:
        return {"id": row["id"], "text": row["text"], "automatic": bool(row["automatic"])}

    def chats_of(me: Person, project_id: str | None = None) -> list[dict]:
        only, args = (" and project_id=?", (me.id, project_id)) if project_id else ("", (me.id,))
        return [chat_view(c) for c in store.rows(
            f"select * from chat where user_id=?{only} and exists (select 1 from message where chat_id=chat.id) "
            "order by updated desc", args)]

    def last_used(me: Person) -> dict:
        rows = store.rows("select value from setting where user_id=? and name='last'", (me.id,))
        last = {"model": next(iter(models)), "effort": "medium", "web": False, "results": 10} | (json.loads(rows[0]["value"]) if rows else {})
        if last["model"] not in models:
            last["model"] = next(iter(models))
        if last["effort"] not in models[last["model"]].efforts:
            last["effort"] = "low"
        return last

    # Coming in and going out

    def welcome(request: Request, person: Person) -> Response:
        answer = JSONResponse({"name": person.name})
        secure = "https" in (request.headers.get("x-forwarded-proto", ""), request.url.scheme)
        answer.set_cookie(COOKIE, accounts.session(person), max_age=SESSION_SECONDS, httponly=True, samesite="lax", secure=secure)
        answer.set_cookie(DEVICE, accounts.device(person), max_age=DEVICE_SECONDS, path="/api/login", httponly=True,
                          samesite="lax", secure=secure)
        return answer

    @app.post("/api/signup")
    def signup(request: Request, body: SignUp) -> Response:
        return welcome(request, accounts.sign_up(body.name, body.password, body.code))

    @app.post("/api/login")
    def login(request: Request, body: LogIn) -> Response:
        return welcome(request, accounts.log_in(body.name, body.password, request.cookies.get(DEVICE)))

    def goodbye() -> Response:
        answer = JSONResponse({})
        answer.delete_cookie(COOKIE, httponly=True, samesite="lax")
        return answer

    @app.post("/api/logout")
    def logout() -> Response:
        return goodbye()

    @app.post("/api/logout-everywhere")
    def logout_everywhere(me: Me) -> Response:
        accounts.log_out_everywhere(me.id)
        return goodbye()

    @app.get("/api/state")
    def state(me: Me) -> dict:
        out = {
            "person": {"id": me.id, "name": me.name}, "vault": store.available(), "search": bool(settings.langsearch_key),
            "models": [{"slug": m.slug, "name": m.name, "maker": m.maker, "efforts": list(m.efforts), "effort_note": m.effort_note}
                       for m in models.values()],
            "projects": [], "chats": [], "credit": None, "last": None,
        }
        try:
            out["projects"] = [dict(p) for p in store.rows("select id, name from project where user_id=? order by name collate nocase", (me.id,))]
            out["chats"] = chats_of(me)
            out["credit"] = asdict(pool.status())
            out["last"] = last_used(me)
        except VaultMissing:
            out["vault"] = False
        return out

    # Chats

    @app.post("/api/chats")
    def new_chat(me: Me, body: NewChat) -> dict:
        if body.project_id is not None:
            mine("project", body.project_id, me)
        last, now, id = last_used(me), clock(), _new_id()
        with store.write() as c:
            c.execute("insert into chat(id, user_id, project_id, title, model, effort, web, results, created, updated) "
                      "values(?,?,?,'',?,?,?,?,?,?)",
                      (id, me.id, body.project_id, last["model"], last["effort"], int(last["web"]), last["results"], now, now))
        return chat_view(mine("chat", id, me))

    @app.get("/api/chats/{chat_id}")
    def get_chat(me: Me, chat_id: str) -> dict:
        chat = mine("chat", chat_id, me)
        turn = runner.active(chat_id)
        sources: dict[str, list] = {}
        for s in store.rows("select s.* from source s join message m on m.id=s.message_id where m.chat_id=? order by s.n", (chat_id,)):
            sources.setdefault(s["message_id"], []).append({k: s[k] for k in ("n", "title", "url", "site")})
        attached: dict[str | None, list] = {}
        for f in store.rows("select * from file where chat_id=? and user_id=? order by created, rowid", (chat_id, me.id)):
            attached.setdefault(f["message_id"], []).append(file_view(f))
        shown = ("id", "role", "text", "status", "note", "model", "effort", "key_number", "cost", "ready_at", "created")
        messages = [{k: m[k] for k in shown} | {"sources": sources.get(m["id"], []), "files": attached.get(m["id"], [])}
                    for m in store.rows("select * from message where chat_id=? order by seq", (chat_id,))]
        for m in messages:
            if ended := runner.unsaved(m["id"]):  # finished, but not on the drive yet
                m |= {k: getattr(ended, k) for k in ("text", "status", "note", "model", "effort", "key_number", "cost", "ready_at")}
                m["sources"] = [ended.sources[n] for n in sorted(ended.sources)]
        return {"chat": chat_view(chat), "turn_id": turn.id if turn else None, "files": attached.get(None, []), "messages": messages}

    @app.patch("/api/chats/{chat_id}")
    def change_chat(me: Me, chat_id: str, body: ChatChange) -> dict:
        chat, change = mine("chat", chat_id, me), body.model_dump(exclude_unset=True)
        if "project_id" in change:
            if chat["project_id"]:
                raise HTTPException(409, "This chat already belongs to a project.")
            if change["project_id"] is not None:
                mine("project", change["project_id"], me)
        model = models.get(change.get("model", chat["model"]))
        if not model:
            raise HTTPException(422, "Choose a model from the list.")
        if change.get("effort", "low") not in model.efforts:
            raise HTTPException(422, f"{model.name} has no {change['effort']} effort.")
        if "model" in change and "effort" not in change and chat["effort"] not in model.efforts:
            change["effort"] = "low"
        if change:
            with store.write() as c:
                c.execute(f"update chat set {', '.join(f'{k}=?' for k in change)} where id=?", (*change.values(), chat_id))
                if change.keys() & {"model", "effort", "web", "results"}:
                    now = {k: chat[k] for k in ("model", "effort", "web", "results")} | change
                    now = {k: now[k] for k in ("model", "effort", "results")} | {"web": bool(now["web"])}
                    c.execute("insert or replace into setting(user_id, name, value) values(?, 'last', ?)", (me.id, json.dumps(now)))
        return chat_view(mine("chat", chat_id, me))

    @app.delete("/api/chats/{chat_id}")
    async def delete_chat(me: Me, chat_id: str) -> dict:
        mine("chat", chat_id, me)
        await runner.stop_chat(chat_id)
        with store.write() as c:
            c.execute("delete from chat where id=?", (chat_id,))
        files.sweep()
        return {}

    @app.post("/api/chats/{chat_id}/messages")
    async def send(me: Me, chat_id: str, body: NewMessage) -> dict:
        mine("chat", chat_id, me)
        for id in body.file_ids:
            if mine("file", id, me)["chat_id"] != chat_id:
                raise Missing
        if not body.text.strip() and not body.file_ids:
            raise HTTPException(422, "Write a message first.")
        return {"turn_id": (await runner.send(chat_id, body.text, body.file_ids)).id}

    @app.post("/api/chats/{chat_id}/read-whole")
    async def read_whole(me: Me, chat_id: str, body: ReadWhole) -> dict:
        chat, file = mine("chat", chat_id, me), mine("file", body.file_id, me)
        if file["chat_id"] != chat_id and (file["project_id"] is None or file["project_id"] != chat["project_id"]):
            raise Missing
        return {"turn_id": (await runner.read_whole(chat_id, body.file_id, body.question)).id}

    @app.post("/api/messages/{message_id}/again")
    async def again(me: Me, message_id: str) -> dict:
        my_message(message_id, me)
        return {"turn_id": (await runner.again(message_id)).id}

    @app.post("/api/messages/{message_id}/continue")
    async def go_on(me: Me, message_id: str) -> dict:
        my_message(message_id, me)
        return {"turn_id": (await runner.go_on(message_id)).id}

    @app.get("/api/turns/{turn_id}/events")
    async def events(me: Me, request: Request, turn_id: str, after: int = 0) -> Response:
        turn, seen = my_turn(turn_id, me), request.headers.get("last-event-id", "")
        after = max(0, after, int(seen) if seen.isdecimal() else 0)
        return StreamingResponse(with_heartbeat(turn.events(after), HEARTBEAT), media_type="text/event-stream",
                                 headers={"X-Accel-Buffering": "no"})

    @app.post("/api/turns/{turn_id}/stop")
    async def stop(me: Me, turn_id: str) -> dict:
        runner.stop(my_turn(turn_id, me).id)
        return {}

    # Files

    @app.post("/api/files")
    async def upload(
        me: Me, file: Annotated[UploadFile, File()], chat_id: Annotated[str | None, Form()] = None,
        project_id: Annotated[str | None, Form()] = None,
    ) -> dict:
        if (chat_id is None) == (project_id is None):
            raise HTTPException(422, "Add a file to a chat or to a project.")
        mine("chat" if chat_id is not None else "project", chat_id if chat_id is not None else project_id, me)
        id = await files.add(me.id, (file.filename or "file")[-300:], await file.read(), chat_id=chat_id, project_id=project_id)
        return file_view(mine("file", id, me))

    @app.get("/api/files/{file_id}")
    def get_file(me: Me, file_id: str) -> dict:
        return file_view(mine("file", file_id, me))

    @app.delete("/api/files/{file_id}")
    async def delete_file(me: Me, file_id: str) -> dict:
        mine("file", file_id, me)
        files.remove(me.id, file_id)
        return {}

    @app.get("/api/files/{file_id}/whole-cost")
    async def whole_cost(me: Me, file_id: str, model: str) -> dict:
        file = mine("file", file_id, me)
        if model not in models:
            raise HTTPException(422, "Choose a model from the list.")
        await catalog.info(models[model].gateway_id)
        return {"cost": round(runner.whole_cost(file_id, model), 2), "parts": -(-file["tokens"] // WHOLE_PART)}

    # Projects

    @app.post("/api/projects")
    def new_project(me: Me, body: NewProject) -> dict:
        id = _new_id()
        with store.write() as c:
            c.execute("insert into project(id, user_id, name, created) values(?,?,?,?)", (id, me.id, body.name, clock()))
        return {"id": id, "name": body.name}

    @app.get("/api/projects/{project_id}")
    def get_project(me: Me, project_id: str) -> dict:
        project = mine("project", project_id, me)
        count = lambda table: store.rows(f"select count(*) from {table}", (project_id,))[0][0]  # noqa: E731
        return {k: project[k] for k in ("id", "name", "instructions", "notes")} | {
            "files": [file_view(f) for f in store.rows("select * from file where project_id=? order by created, rowid", (project_id,))],
            "memories": [memory_view(m) for m in memory.items(me.id, project_id)],
            "chats": chats_of(me, project_id),
            "counts": {
                "chats": len(chats_of(me, project_id)),
                "files": count("file where ?1 in (project_id, (select project_id from chat where chat.id=chat_id))")}}

    @app.patch("/api/projects/{project_id}")
    def change_project(me: Me, project_id: str, body: ProjectChange) -> dict:
        mine("project", project_id, me)
        change = body.model_dump(exclude_unset=True)
        if change:
            with store.write() as c:
                c.execute(f"update project set {', '.join(f'{k}=?' for k in change)} where id=?", (*change.values(), project_id))
        return {}

    @app.delete("/api/projects/{project_id}")
    async def delete_project(me: Me, project_id: str) -> dict:
        mine("project", project_id, me)
        for chat in store.rows("select id from chat where project_id=?", (project_id,)):
            await runner.stop_chat(chat["id"])
        with store.write() as c:
            c.execute("delete from project where id=?", (project_id,))
        files.sweep()
        return {}

    # About you, and memory

    @app.get("/api/profile")
    def get_profile(me: Me) -> dict:
        rows = store.rows("select instructions, notes from profile where user_id=?", (me.id,))
        return {"name": me.name, "instructions": rows[0]["instructions"] if rows else "", "notes": rows[0]["notes"] if rows else "",
                "facts": [memory_view(m) for m in memory.items(me.id, None)]}

    @app.patch("/api/profile")
    def change_profile(me: Me, body: ProfileChange) -> dict:
        with store.write() as c:
            c.execute("insert or ignore into profile(user_id) values(?)", (me.id,))
            for name, value in body.model_dump(exclude_unset=True).items():
                c.execute(f"update profile set {name}=? where user_id=?", (value, me.id))
        return {}

    def remembering(act: Callable, *args: object) -> object:
        try:
            return act(*args)
        except KeyError:
            raise Missing from None
        except ValueError as error:
            raise HTTPException(422, str(error)) from None

    @app.post("/api/memories")
    def new_memory(me: Me, body: NewMemory) -> dict:
        if body.project_id is not None:
            mine("project", body.project_id, me)
        return {"id": remembering(memory.add, me.id, body.project_id, body.text)}

    @app.patch("/api/memories/{memory_id}")
    def change_memory(me: Me, memory_id: str, body: MemoryChange) -> dict:
        remembering(memory.edit, me.id, memory_id, body.text)
        return {}

    @app.delete("/api/memories/{memory_id}")
    def forget_memory(me: Me, memory_id: str) -> dict:
        remembering(memory.forget, me.id, memory_id)
        return {}

    @app.post("/api/memories/{memory_id}/share")
    def share_memory(me: Me, memory_id: str) -> dict:
        return {"id": remembering(memory.share, me.id, memory_id)}

    # The page itself

    app.mount("/assets", StaticFiles(directory=page / "assets", check_dir=False))

    @app.get("/{path:path}")
    def whole_page(path: str) -> Response:
        if path == "api" or path.startswith("api/"):
            raise Missing
        return _page(page)

    return app


def _new_id() -> str:
    return uuid.uuid4().hex
