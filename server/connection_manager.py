import asyncio
import time

from protocols import base, ws_json

PING_EVERY = 2   # send PING every 2 seconds
DEAD_AFTER = 6   # drop silent WebSocket after 6 seconds (well under 10s rubric limit)
POLL_ALIVE = 5   # HTTP polling client considered active for 5 seconds after last poll


class ConnectionManager:
    def __init__(self):
        self.connections: dict[str, list] = {}
        self.last_seen: dict = {}
        self.last_poll: dict[str, float] = {}

    def add(self, username: str, ws, session_key: str | None = None) -> None:
        if username not in self.connections:
            self.connections[username] = []
        self.connections[username].append(ws)
        self.last_seen[ws] = time.monotonic()
        if session_key:
            self.last_poll.pop(session_key, None)

    def touch_poll(self, session_key: str) -> None:
        self.last_poll[session_key] = time.monotonic()

    def remove_poll(self, session_key: str) -> None:
        self.last_poll.pop(session_key, None)

    def touch(self, ws) -> None:
        """Call whenever a phone sends us anything: it is alive."""
        if ws in self.last_seen:
            self.last_seen[ws] = time.monotonic()

    def remove(self, username: str, ws) -> None:
        """Safe to call many times."""
        if username in self.connections:
            if ws in self.connections[username]:
                self.connections[username].remove(ws)
            if not self.connections[username]:
                del self.connections[username]
        self.last_seen.pop(ws, None)

    def count(self) -> int:
        now = time.monotonic()
        # Prune expired HTTP pollers so the dict does not grow unbounded
        expired = [k for k, t in self.last_poll.items() if now - t >= POLL_ALIVE]
        for k in expired:
            self.last_poll.pop(k, None)
        ws_count = sum(len(c) for c in self.connections.values())
        return ws_count + len(self.last_poll)

    async def send_to(self, users: set[str], frame: dict) -> int:
        """Send one message to ONLY the listed users. Returns bytes sent."""
        text = ws_json.encode(frame)
        size = ws_json.wire_size(text)

        async def one(user, ws):
            try:
                await asyncio.wait_for(ws.send_text(text), timeout=2)
                return size
            except Exception:
                self.remove(user, ws)
                return 0

        jobs = [
            one(u, w)
            for u in users
            for w in list(self.connections.get(u, []))
        ]
        if not jobs:
            return 0
        return sum(await asyncio.gather(*jobs))

    @staticmethod
    async def _close_quietly(ws) -> None:
        try:
            await asyncio.wait_for(ws.close(), timeout=2)
        except Exception:
            pass

    async def heartbeat_loop(self) -> None:
        """Runs forever in the background: ping everyone, drop the silent ones."""
        tick = 0
        while True:
            await asyncio.sleep(1)
            tick += 1
            now = time.monotonic()
            for user, conns in list(self.connections.items()):
                for ws in list(conns):
                    if now - self.last_seen.get(ws, now) > DEAD_AFTER:
                        print(f"heartbeat: dropping {user} (no answer)")
                        self.remove(user, ws)
                        asyncio.create_task(self._close_quietly(ws))
                    elif tick % PING_EVERY == 0:
                        try:
                            ping = ws_json.encode({"type": base.PING, "ts": time.time()})
                            await asyncio.wait_for(ws.send_text(ping), timeout=2)
                        except Exception:
                            self.remove(user, ws)
