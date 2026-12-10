import json
class ConnectionManager:
    def __init__(self):
        self.connections = {}  

    def add(self, username, ws):
        if username not in self.connections:
            self.connections[username] = []
        self.connections[username].append(ws)

    def remove(self, username, ws):
        if username in self.connections:
            if ws in self.connections[username]:
                self.connections[username].remove(ws)
            if not self.connections[username]:
                del self.connections[username]

    def count(self):
        return sum(len(conns) for conns in self.connections.values())

        async def send_to(self, users, frame):
        """Send one message to ONLY the listed users. Returns how many bytes were sent."""
        text = json.dumps(frame, ensure_ascii=False)
        total = 0
        for user in users:
            for ws in list(self.connections.get(user, [])):   # list(...) makes a copy
                try:
                    await ws.send_text(text)
                    total += len(text.encode("utf-8"))
                except Exception:
                    self.remove(user, ws)   # a dead phone is dropped, others are unaffected
        return total    