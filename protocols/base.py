CHAT="CHAT"
SYNC="SYNC"
ACK="ACK"
PING="PING"
PONG="PONG"
ERROR="ERROR"
DELETE="DELETE"

CHAT_TYPES=("direct","group")

CHAT_REQUIRED=("client_msg_id","sender","recipient","chat_type","body")
SYNC_REQUIRED=("user","since_seq")
ACK_REQUIRED=("client_msg_id","seq_id")
PING_REQUIRED=("ts",)
PONG_REQUIRED=("ts",)
ERROR_REQUIRED=("code",)
DELETE_REQUIRED=("client_msg_id",)

REQUIRED={
    CHAT:CHAT_REQUIRED,
    SYNC:SYNC_REQUIRED,
    ACK:ACK_REQUIRED,
    PING:PING_REQUIRED,
    PONG:PONG_REQUIRED,
    ERROR:ERROR_REQUIRED,
    DELETE:DELETE_REQUIRED,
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
    for field,value in msg.items():
        if value is None:
            raise ValueError(f"'{field}' must not be null")
    if t==CHAT and msg["chat_type"] not in CHAT_TYPES:
        raise ValueError("chat_type must be 'direct' or 'group'")
    if t==CHAT and not isinstance(msg["body"],str):
        raise ValueError("body must be a string")
    for field,convert in NUMERIC_FIELDS.items():
        if field in msg:
            try:
                msg[field]=convert(msg[field])
            except (TypeError,ValueError):
                raise ValueError(f"'{field}' must be a number")