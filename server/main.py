from fastapi import FastAPI

app = FastAPI()

@app.get("/metrics")
def get_metrics():
    return {"active_connections": 0, "messages_per_sec": 0}