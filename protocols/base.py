CHAT="CHAT"
SYNC="SYNC"
ACK="ACK"
PING="PING"
PONG="PONG"

CHAT_TYPES=("direct","group")

CHAT_REQUIRED=("client_msg_id","sender","recipient","chat_type","body")
SYNC_REQUIRED=("user","since_seq")
ACK_REQUIRED=("client_msg_id","seq_id")
PING_REQUIRED=("ts",)
PONG_REQUIRED=("ts",)

REQUIRED={
    CHAT:CHAT_REQUIRED,
    SYNC:SYNC_REQUIRED,
    ACK:ACK_REQUIRED,
    PING:PING_REQUIRED,
    PONG:PONG_REQUIRED,
}
NUMERIC_FIELDS ={"seq_id":int,"since_seq":int,"ts":float}
def validate(msg:dict)->None:
    """Raise ValueError if msg breaks the rules.Shared by both protocols"""
    t=msg.get("type")
    required=REQUIRED.get(t)
    if required is None:
        raise ValueError(f"unknown type '{t}'")
    for field in required:
        if field not in msg:
            raise ValueError (f"{t} is missing '{field}'")
    if t==CHAT and msg["chat_type"] not in CHAT_TYPES:
        raise ValueError("chat_type must be 'direct' or 'group'")