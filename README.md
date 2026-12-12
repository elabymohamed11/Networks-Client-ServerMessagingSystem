# CSEN Chat — Real-Time Client-Server Messaging System

CSEN 503 (Winter 2026). A real-time messaging system where one laptop runs the FastAPI server and each team member's phone connects as a mobile-friendly web client over the same local Wi-Fi or hotspot. It implements two application-layer protocols, user registration with persistent SQLite storage, and group chat.

**Team:** Mohamed Ismail, Mohamed Ahmed, Hamza Hussein, Moaz Hagag  
**TA:** Hana

## Features

- **Two switchable application-layer protocols** (selectable live in the top bar):
  - **Protocol A (`WS-JSON`):** Persistent WebSocket carrying UTF-8 JSON text frames (`GET /ws`), with server push and 2-second `PING`/`PONG` heartbeat.
  - **Protocol B (`CSEN/1.0` over HTTP):** Custom length-prefixed text-header frames over HTTP `POST /csen`, with client polling and concatenated multi-frame `SYNC` responses.
- **User registration & persistent storage:** Salted `scrypt` password hashes, bearer token authentication, and SQLite (`WAL` mode, write-before-ACK) so full history loads on any device and survives server restarts.
- **Group chat:** Create groups with multiple members; offline members automatically sync missed group messages exactly once; group messages never appear in 1-to-1 chats.
- **Offline synchronization & reliability:** Automatic reconnection with `seq_id` replay and `client_msg_id` deduplication guarantees zero message loss and zero duplicates.
- **Live server metrics dashboard (`/dashboard`):** Real-time active connections, total messages accepted, bytes received/sent, throughput (B/s) chart over the last 60 seconds, and server uptime.

## Project Structure

```text
server/      FastAPI app & routes (main.py), thread-safe SQLite storage (database.py),
             connection tracking & heartbeat (connection_manager.py), live metrics (metrics.py)
client/      Mobile web chat UI (index.html, app.js, style.css) and server dashboard (dashboard.html)
protocols/   Shared message types & validation (base.py), Protocol A (ws_json.py),
             Protocol B CSEN/1.0 framing (http_protocol_b.py)
tests/       Protocol unit tests (test_ws_json.py, test_http_protocol_b.py),
             rubric integration tests (test_integration.py), and performance benchmark (benchmark.py)
docs/        3-page Design Document PDF (design_document.pdf)
```

## How to Run

1. Install Python 3.10+ and project dependencies:
   ```bash
   pip install -r requirements.txt
   ```
2. From the project root, start the server on all network interfaces:
   ```bash
   uvicorn server.main:app --host 0.0.0.0 --port 8000
   ```
3. Find the laptop's local Wi-Fi/hotspot IP address (`ipconfig` on Windows, `ifconfig` or `ip a` on macOS/Linux).
4. On each phone (connected to the same Wi-Fi/hotspot), open `http://<laptop-ip>:8000/`.
5. Register or log in, choose **Protocol A: WS-JSON** or **Protocol B: HTTP-CUSTOM (CSEN/1.0)** from the dropdown, and start chatting.
6. Open `http://<laptop-ip>:8000/dashboard` on the laptop to view live server metrics.

**Notes:**
- If phones cannot reach the laptop, allow TCP port `8000` through the firewall and verify the hotspot does not enable client isolation.
- The `Database/` folder and `Database/chat.db` are created automatically at runtime and ignored by Git. Delete `Database/chat.db` (and any `-wal`/`-shm` files) to reset all users and messages.

## Running Tests & Benchmarks

Run the full automated unit and integration test suite (uses an isolated temporary database):

```bash
python -m unittest discover -s tests -v
```

Run the reproducible performance benchmark (latency, wire-size comparison, and concurrent client scalability):

```bash
python tests/benchmark.py
```

## Protocols Summary

- **Shared message types (`protocols/base.py`):** `CHAT`, `SYNC`, `ACK`, `PING`, `PONG`, `DELETE`, `ERROR`.
- **Protocol A (`protocols/ws_json.py`):** One JSON object per WebSocket text frame, e.g.  
  `{"type":"CHAT","client_msg_id":"...","sender":"alice","recipient":"bob","chat_type":"direct","body":"hi"}`
- **Protocol B (`protocols/http_protocol_b.py`):** Version line `CSEN/1.0`, `KEY:value` headers, `BODY-LEN:<utf8-bytes>`, blank line, followed by exact raw UTF-8 body bytes. Multiple frames may be concatenated back-to-back in a `SYNC` response.

## Key Design Decisions

- **Write-before-ACK durability:** Messages are committed to SQLite (`PRAGMA synchronous=FULL`) before sending `ACK`, so acknowledged messages are never lost across crashes or restarts.
- **Idempotent deduplication:** Every `CHAT` carries a sender-generated `client_msg_id` with a `UNIQUE` database constraint, so retries never create duplicates.
- **Ordered offline sync:** Every stored message receives a monotonically increasing `seq_id`; reconnecting clients request all events with `seq_id > last_seq_id`.
- **Fast disconnect detection:** The server sends `PING` every 2 seconds and drops silent WebSocket clients after 6 seconds (HTTP pollers expire after 5 seconds), keeping `active_connections` accurate within 10 seconds.

## Design Document & Performance Results

Full protocol specifications, additional feature design decisions, and performance evaluation tables are documented in [docs/design_document.pdf](docs/design_document.pdf).
