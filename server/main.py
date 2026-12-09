from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

from server.database import Database
from server.metrics import Metrics

app = FastAPI()
storage = Database("chat.db")    
metrics = Metrics()       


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
    return metrics.snapshot(active_connections=0)