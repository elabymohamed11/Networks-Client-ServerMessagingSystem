import json
from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from pydantic import BaseModel

from server.connection_manager import ConnectionManager
from server.database import Database
from server.metrics import Metrics

app = FastAPI()
storage = Database("chat.db")
metrics = Metrics()
manager = ConnectionManager()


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
        # OFFLINE SYNC: send everything this user missed after number `since`
        for m in storage.messages_since(user, since):
            text = json.dumps({"type": "chat", **m}, ensure_ascii=False)
            await ws.send_text(text)
            metrics.record_out(len(text.encode("utf-8")))

        while True:
            text = await ws.receive_text()
            metrics.record_in(len(text.encode("utf-8")))
            try:
                frame = json.loads(text)
                cid, to, body = frame["client_msg_id"], frame["to"], frame["body"]
            except (ValueError, KeyError, TypeError):
                await ws.send_text(json.dumps({"type": "error", "code": "bad_frame"}))
                continue
            if (not isinstance(cid, str) or not cid or not isinstance(to, str)
                    or not isinstance(body, str) or not body.strip()
                    or not storage.user_exists(to)):
                await ws.send_text(json.dumps({"type": "error", "code": "bad_message"}))
                continue

            seq_id, is_new = storage.save_message(cid, user, to, body)
            if is_new:
                out = {"type": "chat", "seq_id": seq_id, "client_msg_id": cid,
                       "from": user, "to": to, "body": body}
                sent = await manager.send_to({user, to}, out)
                metrics.record_out(sent)
            ack = {"type": "ack", "client_msg_id": cid, "seq_id": seq_id, "duplicate": not is_new}
            await ws.send_text(json.dumps(ack))
            metrics.record_message()
    except WebSocketDisconnect:
        pass
    finally:
        manager.remove(user, ws)