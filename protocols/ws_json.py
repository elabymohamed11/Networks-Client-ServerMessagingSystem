import json
from protocols import base

def encode(msg:dict) ->str:
    """Turn Python dictionary into JSON text"""
    return json.dumps(msg,ensure_ascii=False)

def decode (raw:str) ->dict:
    """ Turn recieved JSON text back into a dictionary or reject it"""
    msg=json.loads(raw)
    if not isinstance(msg,dict) or "type" not in msg:
        raise ValueError("Message must be an object with a 'type'")
    t=msg["type"]
    required=base.REQUIRED.get(t)
    if required is None:
        raise ValueError(f"unknown type '{t}'")
    for field in required:
        if field not in msg:
            raise ValueError(f"{t} is missing '{field}'")
    if t==base.CHAT and msg["chat_type"] not in base.CHAT_TYPES:
        raise ValueError("chat_type must be 'direct' or 'group'")
    return msg
def wire_size(text:str) ->int:
    """How many bytes the text takes on the network"""
    return len(text.encode("utf-8"))