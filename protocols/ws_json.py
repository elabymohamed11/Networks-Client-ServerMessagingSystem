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
    base.validate(msg)
    return msg
def wire_size(text:str) ->int:
    """How many bytes the text takes on the network"""
    return len(text.encode("utf-8"))