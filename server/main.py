from fastapi import FastAPI
from server.metrics import Metrics

app = FastAPI()
metrics = Metrics()


@app.get("/metrics")
def get_metrics():
    return metrics.snapshot(active_connections=0)