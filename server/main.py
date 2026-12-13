import asyncio
from contextlib import asynccontextmanager
import os
from pathlib import Path
import socket
import time

from fastapi.responses import FileResponse
from fastapi import Depends, FastAPI, Header, HTTPException, Request, Response, WebSocket, WebSocketDisconnect
from pydantic import BaseModel

from protocols import base, http_protocol_b, ws_json
from server import auth
from server import database as storage
from server.connection_manager import ConnectionManager
from server.metrics import Metrics
metrics = Metrics()
manager = ConnectionManager()


def _get_lan_ip() -> str:
    """Best-effort detection of the laptop's local Wi-Fi/hotspot IPv4 address."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))
            return s.getsockname()[0]
    except Exception:
        try:
            return socket.gethostbyname(socket.gethostname())
        except Exception:
            return "127.0.0.1"


@asynccontextmanager
async def lifespan(app):
    port = os.environ.get("PORT", "8000")
    lan_ip = _get_lan_ip()
    print("\n================ CSEN 503 Chat Server ================")
    print(f"  Localhost Client : http://127.0.0.1:{port}/")
    print(f"  Phone Join Link  : http://{lan_ip}:{port}/")
    print(f"  Live Dashboard   : http://127.0.0.1:{port}/dashboard")
    print(f"  LAN Dashboard    : http://{lan_ip}:{port}/dashboard")
    print(f"  Metrics JSON     : http://127.0.0.1:{port}/metrics")
    print("======================================================\n", flush=True)
    task = asyncio.create_task(manager.heartbeat_loop())   # start the heartbeat with the server
    yield
    task.cancel()


app = FastAPI(lifespan=lifespan)


def get_user(authorization: str = Header(None)):
    """Who is asking? Reads the token from the 'Authorization: Bearer <token>' header."""
    token = (authorization or "").removeprefix("Bearer ").strip()
    user = auth.user_for_token(token)
    if not user:
        raise HTTPException(status_code=401, detail="invalid token")
    return user


def error_msg(code, cid=None):
    msg = {"type": base.ERROR, "code": code}
    if cid is not None:
        msg["client_msg_id"] = cid
    return msg


def error_frame(code, cid=None):
    return ws_json.encode(error_msg(code, cid))


async def handle_chat(user, frame):
    """Check, save and deliver one CHAT. Returns the ACK or ERROR to send back. Used by both protocols."""
    t0 = time.perf_counter()
    cid, to, body = frame["client_msg_id"], frame["recipient"], frame["body"]
    chat_type = frame["chat_type"]
    if not isinstance(cid, str) or not cid or len(cid) > 64 or "\n" in cid or cid.startswith("del:"):
        return error_msg("bad_client_msg_id")
    if not body.strip():
        return error_msg("bad_body", cid)
    if not isinstance(to, str):
        return error_msg("bad_recipient", cid)
    if chat_type == "direct" and not storage.user_exists(to):
        return error_msg("unknown_user", cid)
    if chat_type == "group" and not storage.is_member(to, user):
        return error_msg("not_a_member", cid)
    row, is_new = storage.save_message(cid, user, to, chat_type == "group", body)
    if row["sender"] != user:
        return error_msg("id_taken", cid)
    if is_new:
        sent = await manager.send_to(storage.who_gets(row), storage.row_to_msg(row))
        metrics.record_out(sent)
        metrics.record_message()
        metrics.record_latency((time.perf_counter() - t0) * 1000.0)
    return {"type": base.ACK, "client_msg_id": cid, "seq_id": row["seq"]}

async def handle_delete(user, frame):
    """Delete one of the user's own messages for everyone. Returns ACK or ERROR."""
    cid = frame["client_msg_id"]
    try:
        ev, is_new, err = storage.delete_message(cid, user)
        if err:
            return error_msg(err)
        if is_new:
            sent = await manager.send_to(storage.who_gets(ev), storage.row_to_msg(ev))
            metrics.record_out(sent)
        return {"type": base.ACK, "client_msg_id": cid, "seq_id": ev["seq"]}
    except Exception as e:
        print("delete error:", e)
        return error_msg("server_error")

class Credentials(BaseModel):
    username: str
    password: str


@app.post("/register")
def register(c: Credentials):
    name = c.username.strip().lower()
    if not name or "\n" in name or len(c.password) < 4:
        raise HTTPException(status_code=400, detail="Username required, password at least 4 characters")
    if not auth.register(name, c.password):
        raise HTTPException(status_code=409, detail="Username already taken")
    return {"ok": True, "username": name}


@app.post("/login")
def login(c: Credentials):
    name = c.username.strip().lower()
    if not auth.check_login(name, c.password):
        raise HTTPException(status_code=401, detail="Wrong username or password")
    return {"token": auth.create_token(name), "username": name}



class GroupIn(BaseModel):
    name: str


class MemberIn(BaseModel):
    username: str


@app.post("/groups")
def create_group(g: GroupIn, user: str = Depends(get_user)):
    name = g.name.strip()
    if not name or "\n" in name:
        raise HTTPException(status_code=400, detail="Group name required")
    if storage.group_exists(name) or storage.user_exists(name):   # a name must be unique
        raise HTTPException(status_code=409, detail="Name already taken")
    storage.create_group(name, [user])            # the creator is the first member
    return {"group": name}

@app.post("/groups/{group}/members")
def add_member(group: str, m: MemberIn, user: str = Depends(get_user)):
    if not storage.is_member(group,user):
        raise HTTPException(status_code=403, detail="Only members can add people")
    new=m.username.strip().lower()
    if not storage.user_exists(new):
        raise HTTPException(status_code=404, detail="Unknown user")
    storage.create_group(group,[new])
    return {"ok": True}


DASHBOARD = Path(__file__).resolve().parent.parent / "client" / "dashboard.html"


@app.get("/dashboard")
def dashboard():
    return FileResponse(DASHBOARD)

CLIENT = Path(__file__).resolve().parent.parent / "client" / "index.html"

@app.get("/")
def index():
    return FileResponse(CLIENT)

@app.get("/app.js")
def app_js():
    return FileResponse(CLIENT.parent / "app.js")

@app.get("/style.css")
def style_css():
    return FileResponse(CLIENT.parent / "style.css")

@app.get("/metrics")
def get_metrics():
    return metrics.snapshot(active_connections=manager.count())

@app.get("/users")
def users(user: str = Depends(get_user)):
    return [u for u in storage.list_users() if u != user]

@app.get("/groups")
def my_groups(user: str = Depends(get_user)):
    return storage.groups_of(user)

@app.post("/csen")
async def csen_endpoint(request: Request, user: str = Depends(get_user)):
    """Protocol B: the request body is one CSEN/1.0 frame (CHAT or SYNC)."""
    manager.touch_poll(user)                      #make sure user is active
    def reply(data, status=200):
        metrics.record_out(len(data))
        return Response(data, status_code=status, media_type="application/octet-stream")

    raw = await request.body()
    metrics.record_in(len(raw))
    try:
        frame, leftover = http_protocol_b.decode(raw)
        if leftover:
            raise ValueError("only one frame per request")
    except ValueError:
        return reply(http_protocol_b.encode(error_msg("bad_frame")), 400)

    if frame["type"] == base.SYNC: 
        missed = storage.messages_since(user, frame["since_seq"])
        return reply(b"".join(http_protocol_b.encode(m) for m in missed))
    if frame["type"] == base.DELETE:
        result = await handle_delete(user, frame)
        return reply(http_protocol_b.encode(result), 400 if result["type"] == base.ERROR else 200)
    if frame["type"] != base.CHAT:
        return reply(http_protocol_b.encode(error_msg("unknown_type")), 400)

    try:
        result = await handle_chat(user, frame)
    except Exception as e:
        print("chat error:", e)
        result = error_msg("server_error", frame.get("client_msg_id"))
    status = 400 if result["type"] == base.ERROR else 200
    return reply(http_protocol_b.encode(result), status)


async def replay(ws, user, since):
    """Send every message this user missed (seq_id > since)."""
    for m in storage.messages_since(user, since):
        text = ws_json.encode(m)
        await ws.send_text(text)
        metrics.record_out(ws_json.wire_size(text))

@app.websocket("/ws")
async def ws_endpoint(ws: WebSocket, token: str = "", since: int = 0):
    """Protocol A: one WebSocket per phone, one JSON message per frame."""
    user = auth.user_for_token(token)
    if not user:
        await ws.close(code=4401)
        return
    await ws.accept()
    manager.add(user, ws)
    try:
        await replay(ws, user, since)
        while True:
            text = await ws.receive_text()
            manager.touch(ws)
            metrics.record_in(ws_json.wire_size(text))
            try:
                frame = ws_json.decode(text)
            except ValueError:
                await ws.send_text(error_frame("bad_frame"))
                continue
            kind = frame["type"]
            if kind == base.PONG:
                continue
            if kind == base.SYNC:
                await replay(ws, user, frame["since_seq"])
                continue
            if kind == base.DELETE:
                await ws.send_text(ws_json.encode(await handle_delete(user, frame)))
                continue
            if kind != base.CHAT:
                await ws.send_text(error_frame("unknown_type"))
                continue
            try:
                answer = await handle_chat(user, frame)
            except Exception as e:
                print("chat error:", e)
                answer = error_msg("server_error", frame.get("client_msg_id"))
            await ws.send_text(ws_json.encode(answer))
    except WebSocketDisconnect:
        pass
    except Exception as e:
        print("ws error:", e)
    finally:
        manager.remove(user, ws)