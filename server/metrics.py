from collections import deque
import time


class Metrics:
    def __init__(self):
        self.started = time.time()
        self.total_messages = 0
        self.bytes_in = 0
        self.bytes_out = 0
        self.latencies_ms = deque(maxlen=200)

    def record_in(self, nbytes):
        """Call when the server RECEIVES something."""
        self.bytes_in += nbytes

    def record_out(self, nbytes):
        """Call when the server SENDS something."""
        self.bytes_out += nbytes

    def record_message(self):
        """Call once for every chat message the server accepts."""
        self.total_messages += 1

    def record_latency(self, ms):
        """Record server-side message handling latency in milliseconds."""
        self.latencies_ms.append(ms)

    def snapshot(self, active_connections):
        """Return all the numbers as one dictionary."""
        avg_latency = (
            round(sum(self.latencies_ms) / len(self.latencies_ms), 2)
            if self.latencies_ms
            else 0.0
        )
        return {
            "uptime_seconds": round(time.time() - self.started, 1),
            "active_connections": active_connections,
            "total_messages": self.total_messages,
            "avg_latency_ms": avg_latency,
            "bytes_in": self.bytes_in,
            "bytes_out": self.bytes_out,
        }