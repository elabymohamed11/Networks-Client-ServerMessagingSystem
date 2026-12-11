import asyncio
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Header, HTTPException, WebSocket, WebSocketDisconnect
from pydantic import BaseModel

from protocols import base, ws_json
from server import database as storage
from server.connection_manager import ConnectionManager
from server.metrics import Metrics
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
    msg = {"type": base.ERROR, "code": code}
    if cid is not None:
        msg["client_msg_id"] = cid
    return ws_json.encode(msg)


class Credentials(BaseModel):
    username: str
    password: str


@app.post("/register")
def register(c: Credentials):
    name = c.username.strip().lower()
    if not name or len(c.password) < 4:
        raise HTTPException(status_code=400, detail="Username required, password at least 4 characters")
    if not storage.register(name, c.password):
        raise HTTPException(status_code=409, detail="Username already taken")
    return {"ok": True, "username": name}


@app.post("/login")
def login(c: Credentials):
    name = c.username.strip().lower()
    if not storage.check_login(name, c.password):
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
    if storage.group_exists(name) or storage.user_exists(name):   # a name must be unique
        raise HTTPException(status_code=409, detail="Name already taken")
    storage.create_group(name, [user])            # the creator is the first member
    return {"group": name}

@app.post("/groups/{group}/members")
def add_member(group: str, m: MemberIn, user: str = Depends(get_user)):
    if not in storage.is_member(group,user):
        raise HTTPException(status_code=403, detail="Only members can add people")
    new=m.username.strip().lower()
    if not storage.user_exists(new):
        raise HTTPException(status_code=404, detail="Unknown user")
    storage.create_group(group,[new])
    return {"ok": True}


@app.get("/metrics")
def get_metrics():
    return metrics.snapshot(active_connections=manager.count())

async def replay(ws, user, since):
    """Send every message this user missed (seq_id > since)."""
    for m in storage.messages_since(user, since):
        text = ws_json.encode(m)
        await ws.send_text(text)
        metrics.record_out(ws_json.wire_size(text))

@app.websocket("/ws")
async def ws_endpoint(ws: WebSocket, token: str = "", since: int = 0):
    user = storage.user_for_token(token)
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
            except (ValueError):
                await ws.send_text(error_frame("bad_frame"))
                continue
            kind=frame["type"]
            if kind == base.PONG:
                continue
            if kind == base.SYNC:
                await replay(ws, user, frame["since_seq"])
                continue
            if kind != base.CHAT:
                await ws.send_text(error_frame("unknown_type"))
                continue
            cid, to, body = frame["client_msg_id"], frame["recipient"], frame["body"]
            chat_type = frame["chat_type"]
            if not isinstance(cid, str) or not cid or len(cid) > 64:
                await ws.send_text(error_frame("bad_client_msg_id"))
                continue
            if not body.strip():
                await ws.send_text(error_frame("bad_body", cid))
                continue
            if not isinstance(to, str):
                await ws.send_text(error_frame("bad_recipient", cid))
                continue
            if chat_type == "direct" and not storage.user_exists(to):
                await ws.send_text(error_frame("unknown_user", cid))
                continue
            if chat_type == "group" and not storage.is_member(to, user):
                await ws.send_text(error_frame("not_a_member", cid))
                continue
            row, is_new = storage.save_message(cid, user, to, chat_type=="group", body)
            if is_new:
                sent = await manager.send_to(storage.who_gets(row), storage.row_to_msg(row))
                metrics.record_out(sent)
            ack = ws_json.encode({"type": base.ACK, "client_msg_id": cid, "seq_id": row["seq"]})
            await ws.send_text(ack)
            metrics.record_message()
    except WebSocketDisconnect:
        pass
    except Exception as e:
        print("ws error:", e)
    finally:
        manager.remove(user, ws)