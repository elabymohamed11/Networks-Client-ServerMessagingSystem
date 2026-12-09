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