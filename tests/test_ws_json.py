from protocols import ws_json as p      # "as p" gives it a short nickname

# A deliberately nasty message: Arabic, quotes, braces, pipe, backslash,
# literal \n and \t typed as characters, plus a real newline and tab.
tricky = 'مرحبا "q" {x} a|b \\ literal\\n and \\t\nline2\ttab'

msg = {"type": "CHAT", "client_msg_id": "1", "sender": "a",
       "recipient": "b", "chat_type": "direct", "body": tricky}

wire = p.encode(msg)       # dictionary -> text (what travels on the network)
back = p.decode(wire)      # text -> dictionary (what the receiver gets)

print("wire text :", wire)
print("same body :", back["body"] == tricky)   # == asks "are they equal?"
print("bytes     :", p.wire_size(wire))

good = [
    {"type": "ACK", "client_msg_id": "1", "seq_id": 7},
    {"type": "SYNC", "user": "a", "since_seq": 0},
    {"type": "PING", "ts": 1.5},
    {"type": "PONG", "ts": 1.5},
]
for m in good:
    assert p.decode(p.encode(m)) == m      # assert = crash if False
print("all valid types round-trip")

for bad in ({"type": "CHAT"}, {"type": "HELLO"}, {"type": "SYNC", "user": "a"}):
    try:
        p.decode(p.encode(bad))
        print("NOT REJECTED:", bad)
    except ValueError as e:                 # try/catch in Java
        print("rejected:", e)