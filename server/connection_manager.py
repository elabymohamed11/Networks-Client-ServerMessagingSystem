import asyncio
from protocols import base, ws_json
import time

PING_EVERY = 3    
DEAD_AFTER = 8    


class ConnectionManager:
    def __init__(self):
        self.connections = {}   
        self.last_seen = {}   
        self.last_poll={}  

    def add(self, username, ws):
        if username not in self.connections:
            self.connections[username] = []
        self.connections[username].append(ws)
        self.last_seen[ws] = time.monotonic()

    def touch_poll(self, user):
        self.last_poll[user] = time.monotonic()

    def touch(self, ws):
        """Call whenever a phone sends us anything: it is alive."""
        if ws in self.last_seen:
            self.last_seen[ws] = time.monotonic()

    def remove(self, username, ws):
        """Safe to call many times."""
        if username in self.connections:
            if ws in self.connections[username]:
                self.connections[username].remove(ws)
            if not self.connections[username]:
                del self.connections[username]
        self.last_seen.pop(ws, None)

    def count(self):
        now = time.monotonic()
        http = sum(1 for t in self.last_poll.values() if now - t < POLL_ALIVE)
        return sum(len(c) for c in self.connections.values()) + http

    def count(self):
        """How many phones are connected right now."""
        return sum(len(conns) for conns in self.connections.values())

    async def send_to(self, users, frame):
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

    jobs = [one(u, w) for u in users for w in list(self.connections.get(u, []))]
    return sum(await asyncio.gather(*jobs))

    @staticmethod
    async def _close_quietly(ws):
        try:
            await asyncio.wait_for(ws.close(), timeout=2)
        except Exception:
            pass

    async def heartbeat_loop(self):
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