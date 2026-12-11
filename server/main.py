import asyncio
import json
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Header, HTTPException, WebSocket
from pydantic import BaseModel

from server.connection_manager import ConnectionManager
from server.fake_storage import FakeStorage
from server.metrics import Metrics

storage = FakeStorage()
metrics = Metrics()
manager = ConnectionManager()


@asynccontextmanager
async def lifespan(app):
    task = asyncio.create_task(manager.heartbeat_loop())   # start the heartbeat with the server
    yield
    task.cancel()


app = FastAPI(lifespan=lifespan)


def get_user(authorization: str = Header(None)):
    """Who is asking? Reads the token from the 'Authorization: Bearer <token>' header."""
    token = (authorization or "").removeprefix("Bearer ").strip()
    user = storage.user_for_token(token)
    if not user:
        raise HTTPException(status_code=401, detail="invalid token")
    return user


def error_frame(code, cid=None):
    return json.dumps({"type": "error", "code": code, "client_msg_id": cid})


class Credentials(BaseModel):
    username: str
    password: str


@app.post("/register")
def register(c: Credentials):
    name = c.username.strip().lower()
    if not name or len(c.password) < 4:
        raise HTTPException(status_code=400, detail="Username required, password at least 4 characters")
    if not storage.create_user(name, c.password):
        raise HTTPException(status_code=409, detail="Username already taken")
    return {"ok": True, "username": name}


@app.post("/login")
def login(c: Credentials):
    name = c.username.strip().lower()
    if not storage.verify_user(name, c.password):
        raise HTTPException(status_code=401, detail="Wrong username or password")
    return {"token": storage.create_token(name), "username": name}



class GroupIn(BaseModel):
    name: str


class MemberIn(BaseModel):
    username: str


@app.post("/groups")
def create_group(g: GroupIn, user: str = Depends(get_user)):
    name = g.name.strip()
    if not name:
        raise HTTPException(status_code=400, detail="Group name required")
    return {"group_id": storage.create_group(name, user)}


@app.post("/groups/{group_id}/members")
def add_member(group_id: int, m: MemberIn, user: str = Depends(get_user)):
    if user not in storage.group_members(group_id):
        raise HTTPException(status_code=403, detail="Only members can add people")
    if not storage.add_group_member(group_id, m.username.strip().lower()):
        raise HTTPException(status_code=404, detail="Unknown group or user")
    return {"ok": True, "members": storage.group_members(group_id)}


@app.get("/metrics")
def get_metrics():
    return metrics.snapshot(active_connections=manager.count())


@app.websocket("/ws")
async def ws_endpoint(ws: WebSocket, token: str = "", since: int = 0):
    user = storage.user_for_token(token)
    if not user:
        await ws.close(code=4401)
        return
    await ws.accept()
    manager.add(user, ws)
    try:

        for m in storage.messages_since(user, since):
            text = json.dumps({"type": "chat", **m}, ensure_ascii=False)
            await ws.send_text(text)
            metrics.record_out(len(text.encode("utf-8")))

        while True:
            text = await ws.receive_text()
            manager.touch(ws)
            metrics.record_in(len(text.encode("utf-8")))
            try:
                frame = json.loads(text)
                kind = frame.get("type", "chat")
            except (ValueError, AttributeError):
                await ws.send_text(error_frame("bad_frame"))
                continue
            if kind == "pong":
                continue
            if kind == "ping":
                await ws.send_text(json.dumps({"type": "pong"}))
                continue
            if kind != "chat":
                await ws.send_text(error_frame("unknown_type"))
                continue


            cid, to, body = frame.get("client_msg_id"), frame.get("to"), frame.get("body")
            chat_kind = frame.get("kind", "direct")
            if not isinstance(cid, str) or not cid or len(cid) > 64:
                await ws.send_text(error_frame("bad_client_msg_id", cid))
                continue
            if not isinstance(body, str) or not body.strip():
                await ws.send_text(error_frame("bad_body", cid))
                continue
            if chat_kind == "direct":
                if not isinstance(to, str) or not storage.user_exists(to):
                    await ws.send_text(error_frame("unknown_user", cid))
                    continue
                recipients = {user, to}
            elif chat_kind == "group":
                try:
                    gid = int(to)
                except (TypeError, ValueError):
                    await ws.send_text(error_frame("bad_group", cid))
                    continue
                members = storage.group_members(gid)
                if user not in members:
                    await ws.send_text(error_frame("not_a_member", cid))
                    continue
                recipients, to = set(members), str(gid)
            else:
                await ws.send_text(error_frame("bad_kind", cid))
                continue

            seq_id, is_new = storage.save_message(cid, user, to, body, chat_kind)
            if is_new:
                out = {"type": "chat", "seq_id": seq_id, "client_msg_id": cid,
                       "kind": chat_kind, "from": user, "to": to, "body": body}
                sent = await manager.send_to(recipients, out)
                metrics.record_out(sent)
            ack = json.dumps({"type": "ack", "client_msg_id": cid, "seq_id": seq_id, "duplicate": not is_new})
            await ws.send_text(ack)
            metrics.record_message()
    except Exception:
        pass
    finally:
        manager.remove(user, ws)