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