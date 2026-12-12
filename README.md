# Networks-Client-ServerMessagingSystem
# CSEN Chat: Real-Time Client-Server Messaging

CSEN 503, Winter 2026. A chat system where one laptop runs the server and each team member's phone is a client (a mobile web page). It implements two application-layer protocols, user accounts with saved history, and group chat.

**Team:** <Mohamed Ismail>, <Mohamed Ahmed>, <Hamza Hussein>, <Moaz Haggag>
**TA:** <Hana>

## Features

- Two protocols you can choose at login:
  - **Protocol A:** WebSocket carrying JSON text messages (server pushes live).
  - **Protocol B (CSEN/1.0):** custom text-header frames over HTTP `POST /csen` (client polls).
- Registration and login (passwords stored as salted scrypt hashes).
- Persistent storage in SQLite: full history on any device, nothing lost on server restart.
- Group chat: create a group, add members, offline members receive missed messages once.
- Offline sync: a phone that reconnects automatically receives what it missed.
- Live server dashboard at `/dashboard`: active connections, messages accepted, bytes in/out, traffic chart, uptime.

## Project structure

```
server/      FastAPI app (main.py), SQLite storage (database.py),
             connection tracking and heartbeat (connection_manager.py), metrics (metrics.py)
client/      index.html (phone chat app), dashboard.html (server metrics page)
protocols/   base.py (message types and validation), ws_json.py (Protocol A), http_protocol_b.py (Protocol B)
docs/        design PDF
```

## How to run

1. Install Python 3.10+ and the dependencies:
   ```
   pip install fastapi "uvicorn[standard]"
   ```
2. From the project root (the folder containing `server/`, `client/` and `protocols/`), start the server:
   ```
   uvicorn server.main:app --host 0.0.0.0 --port 8000
   ```
3. Find the laptop's Wi-Fi IP address (`ipconfig` on Windows, `ifconfig` or `ip a` on Mac/Linux).
4. On each phone (same Wi-Fi or hotspot), open `http://<laptop-ip>:8000/`.
5. Register or log in, pick Protocol A or B in the dropdown, and choose a chat.
6. Open `http://<laptop-ip>:8000/dashboard` on the laptop to watch the metrics.

Notes:
- If phones cannot connect, allow port 8000 through the laptop firewall and check that the hotspot does not block device-to-device traffic (client isolation).
- The database file `chat.db` is created in the folder you start the server from. Delete it to reset all users and messages.

## Protocols (summary)

**Message types:** `CHAT`, `SYNC`, `ACK`, `PING`, `PONG`, `ERROR` (defined in `protocols/base.py`).

**Protocol A:** each message is one JSON object in one WebSocket text frame, for example
`{"type":"CHAT","client_msg_id":"...","sender":"alice","recipient":"bob","chat_type":"direct","body":"hi"}`.

**Protocol B:** each frame is a version line `CSEN/1.0`, `KEY:value` header lines, `BODY-LEN:<bytes>`, a blank line, then exactly `BODY-LEN` bytes of body. Several frames can be sent back to back.

Full field tables and the comparison of A and B are in `docs/<design-document>.pdf`.

## Design decisions

- A message is saved to disk before the sender gets its ACK, so an acknowledged message is never lost.
- Each message has a sender-made `client_msg_id`; the server stores a given id once, so retries never create duplicates.
- Each message gets a server `seq_id`; a reconnecting client asks for everything after the last `seq_id` it received.
- The server pings every 2 seconds and drops a connection that stays silent for 6 seconds.

## Performance results

See the design PDF for latency, protocol comparison and scalability measurements.