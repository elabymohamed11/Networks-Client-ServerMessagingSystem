import time


class Metrics:
    def __init__(self):
        self.started = time.time()
        self.total_messages = 0
        self.bytes_in = 0
        self.bytes_out = 0

    def record_in(self, nbytes):
        """Call when the server RECEIVES something."""
        self.bytes_in += nbytes

    def record_out(self, nbytes):
        """Call when the server SENDS something."""
        self.bytes_out += nbytes

    def record_message(self):
        """Call once for every chat message the server accepts."""
        self.total_messages += 1

    def snapshot(self, active_connections):
        """Return all the numbers as one dictionary."""
        return {
            "uptime_seconds": round(time.time() - self.started, 1),
            "active_connections": active_connections,
            "total_messages": self.total_messages,
            "bytes_in": self.bytes_in,
            "bytes_out": self.bytes_out,
        }