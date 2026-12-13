# CSEN 503 Real-Time Messaging System

A chat system for phones on the same Wi-Fi network. One laptop runs the server; phones use a web page.

## Features
- Two application-layer protocols: **A** (WebSocket + JSON) and **B** (custom CSEN/1.0 frames over HTTP)
- Registration, login and persistent history (SQLite)
- Group chat, delete for everyone, offline sync without duplicates
- Live server dashboard

## Folders
| Folder | Contents |
|---|---|
| `client/` | Web interface and dashboard |
| `server/` | Routes, connection manager, database, metrics |
| `protocols/` | Message types, encoders and decoders |
| `tests/` | Protocol tests |
| `perf/` | Performance script and results |
| `docs/` | Design document (`report.pdf`) |

## Run
Requires Python 3. From the repository root:

```
pip install -r requirements.txt
python -m uvicorn server.main:app --host 0.0.0.0 --port 8000
```

1. Connect the laptop and phones to the same Wi-Fi.
2. Find the laptop's Wi-Fi IPv4 address (`ipconfig` on Windows).
3. On each phone open `http://<IPv4>:8000`, register, and log in.
4. Choose Protocol A or B from the menu at the top.
5. Dashboard: `http://<IPv4>:8000/dashboard`

If phones cannot connect, allow port 8000 through the firewall.

## Performance measurements
With the server running, in a second terminal:

```
pip install httpx websockets
python perf/measure.py
```
Results are written to `perf/results.md`. The script creates test users in `chat.db`.
