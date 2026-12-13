"""Performance measurements. Start the server first, then from the repo root:
       python perf/measure.py                        (server on this laptop)
       python perf/measure.py http://192.168.1.5:8000   (from another laptop, over Wi-Fi)
"""
import asyncio, json, random, statistics, sys, time, uuid
from pathlib import Path
import httpx, websockets

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))   # so "protocols" is found
from protocols import http_protocol_b as b, ws_json

URL = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000"
SAMPLES = 30
BODY = "x" * 100          # 100-byte message
POLL = 0.7                # same polling gap as the phone page (Protocol B)
RUN = uuid.uuid4().hex[:4]


async def new_user(http, i):
    name = f"perf_{RUN}_{i}"
    c = {"username": name, "password": "1234"}
    await http.post("/register", json=c)
    return name, (await http.post("/login", json=c)).json()["token"]


def chat(sender, to, chat_type="direct", body=BODY):
    return {"type": "CHAT", "client_msg_id": uuid.uuid4().hex, "sender": sender,
            "recipient": to, "chat_type": chat_type, "body": body}


async def open_ws(token):
    """Open a Protocol A connection. CHAT arrival times go into a queue."""
    ws = await websockets.connect(URL.replace("http", "ws", 1) + f"/ws?token={token}")
    inbox = asyncio.Queue()

    async def reader():
        async for text in ws:
            m = json.loads(text)
            if m["type"] == "PING":                 # answer or the server drops us
                await ws.send(json.dumps({"type": "PONG", "ts": m["ts"]}))
            elif m["type"] == "CHAT":
                inbox.put_nowait((m["client_msg_id"], time.perf_counter()))
    return ws, inbox, asyncio.create_task(reader())


async def wait_for_id(inbox, cid):
    while True:
        got, when = await asyncio.wait_for(inbox.get(), 10)
        if got == cid:
            return when


def summary(times):
    ms = sorted(t * 1000 for t in times)
    return f"{statistics.mean(ms):.1f} | {statistics.median(ms):.1f} | {ms[int(0.95 * (len(ms) - 1))]:.1f}"


async def latency_a(sender, receiver):
    ws1, _, t1 = await open_ws(sender[1])
    ws2, inbox, t2 = await open_ws(receiver[1])
    times = []
    for _ in range(SAMPLES):
        m = chat(sender[0], receiver[0])
        start = time.perf_counter()
        await ws1.send(ws_json.encode(m))
        times.append(await wait_for_id(inbox, m["client_msg_id"]) - start)
        await asyncio.sleep(0.1)
    await ws1.close(); await ws2.close()
    return times


async def latency_b(http, sender, receiver):
    arrived, since = {}, 0

    async def poll():
        nonlocal since
        while True:
            frame = b.encode({"type": "SYNC", "user": receiver[0], "since_seq": since})
            data = (await http.post("/csen", content=frame,
                                    headers={"Authorization": "Bearer " + receiver[1]})).content
            while data:
                m, data = b.decode(data)
                since = max(since, m["seq_id"])
                arrived[m["client_msg_id"]] = time.perf_counter()
            await asyncio.sleep(POLL)

    task = asyncio.create_task(poll())
    await asyncio.sleep(1)
    times = []
    for _ in range(SAMPLES):
        await asyncio.sleep(random.random() * POLL)     # send at a random moment in the poll cycle
        m = chat(sender[0], receiver[0])
        start = time.perf_counter()
        await http.post("/csen", content=b.encode(m), headers={"Authorization": "Bearer " + sender[1]})
        while m["client_msg_id"] not in arrived:
            await asyncio.sleep(0.005)
        times.append(arrived[m["client_msg_id"]] - start)
    task.cancel()
    return times


def header_bytes(headers):
    return sum(len(k) + len(v) + 4 for k, v in headers.raw)   # "name: value\r\n"


async def sizes(http, sender, receiver):
    """Bytes to send one message and get its ACK, for several body sizes."""
    rows = []
    for n in (10, 100, 1000):
        m = chat(sender[0], receiver[0], body="x" * n)
        ack = {"type": "ACK", "client_msg_id": m["client_msg_id"], "seq_id": 1000}
        a_total = ws_json.wire_size(ws_json.encode(m)) + ws_json.wire_size(ws_json.encode(ack))
        r = await http.post("/csen", content=b.encode(m), headers={"Authorization": "Bearer " + sender[1]})
        frames = len(b.encode(m)) + len(r.content)
        total = frames + header_bytes(r.request.headers) + header_bytes(r.headers)
        rows.append(f"| {n} | {a_total} | {frames} | {total} |")
    return rows


async def group_scaling(http, users):
    """Time until EVERY online member has a group message (Protocol A)."""
    rows = []
    for size in (3, 10, 25):
        members = users[:size]
        group = f"perfg_{RUN}_{size}"
        auth = {"Authorization": "Bearer " + members[0][1]}
        await http.post("/groups", json={"name": group}, headers=auth)
        for name, _ in members[1:]:
            await http.post(f"/groups/{group}/members", json={"username": name}, headers=auth)
        conns = [await open_ws(token) for _, token in members]
        times = []
        for _ in range(SAMPLES):
            m = chat(members[0][0], group, "group")
            start = time.perf_counter()
            await conns[0][0].send(ws_json.encode(m))
            arrivals = await asyncio.gather(*(wait_for_id(c[1], m["client_msg_id"]) for c in conns))
            times.append(max(arrivals) - start)
            await asyncio.sleep(0.1)
        for c in conns:
            await c[0].close()
        rows.append(f"| {size} | {summary(times)} |")
    return rows


async def main():
    async with httpx.AsyncClient(base_url=URL, timeout=15) as http:
        users = [await new_user(http, i) for i in range(25)]
        a, z = users[0], users[1]
        out = [f"Setup: server {URL}, {SAMPLES} samples per row, 100-byte messages.", "",
               "## 1. Latency, sender to recipient (ms)",
               "| Protocol | Mean | Median | 95th percentile |", "|---|---|---|---|",
               f"| A (WebSocket + JSON) | {summary(await latency_a(a, z))} |",
               f"| B (HTTP + CSEN, polls every {POLL} s) | {summary(await latency_b(http, a, z))} |", "",
               "## 2. Bytes to send one message and receive the ACK",
               "| Body | A: JSON | B: CSEN frames | B: frames + HTTP headers |", "|---|---|---|---|",
               *await sizes(http, a, z), "",
               "## 3. Group chat scaling: time until all members receive (ms)",
               "| Members | Mean | Median | 95th percentile |", "|---|---|---|---|",
               *await group_scaling(http, users)]
    text = "\n".join(out)
    print(text)
    Path(__file__).with_name("results.md").write_text(text, encoding="utf-8")

asyncio.run(main())