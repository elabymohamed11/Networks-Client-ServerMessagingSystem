import json
from protocols import base

def encode(msg:dict) ->str:
    """Turn Python dictionary into JSON text"""
    return json.dumps(msg,ensure_ascii=False)   #ascii= false to make arabic letter accepted

def decode (raw:str) ->dict:
    """ Turn recieved JSON text back into a dictionary or reject it"""
    msg=json.loads(raw)
    if not isinstance(msg,dict) or "type" not in msg:
        raise ValueError("Message must be an object with a 'type'") #reject if the msg is not found in JSON or its an object without a type 
    base.validate(msg)  # check the msg fields and type,etc from the base file
    return msg

def wire_size(text:str) ->int:
    """How many bytes the text takes on the network"""
    return len(text.encode("utf-8"))    #len counts characters but the network send bytes so encode first 