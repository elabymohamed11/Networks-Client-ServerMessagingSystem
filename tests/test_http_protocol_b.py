from protocols import http_protocol_b as b
from protocols import ws_json as a

tricky = 'مرحبا "q" {x} a|b \\ literal\\n and \\t\nline2\ttab'
msg = {"type": "CHAT", "client_msg_id": "1", "sender": "a",
       "recipient": "b", "chat_type": "direct", "body": tricky}

frame = b.encode(msg)
print(frame)
back, rest = b.decode(frame)
print("same dict :", back == msg, "| leftover:", rest)

arabic = dict(msg, body="مرحبا")          # copy of msg with a new body
print(b.encode(arabic))                   # look for BODY-LEN: 10

two = b.encode(msg) + b.encode(arabic)    # two frames glued together
m1, rest = b.decode(two)
m2, rest = b.decode(rest)
print("two frames:", m1 == msg, m2 == arabic, rest == b"")

try:
    b.decode(frame[:-3])                  # chop 3 bytes off the end
    print("NOT REJECTED")
except ValueError as e:
    print("rejected:", e)

ack = {"type": "ACK", "client_msg_id": "1", "seq_id": 7}
print("A == B    :", a.decode(a.encode(ack)) == b.decode(b.encode(ack))[0])