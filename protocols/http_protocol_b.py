"""Protocol B: our own text format "CSEN/1.0", sent inside HTTP POST requests.

A frame on the wire looks like this (each header on its own line):

    CSEN/1.0                  <- version line
    TYPE:CHAT                 <- one NAME:value line per field
    CLIENT-MSG-ID:ab12
    ...
    BODY-LEN:5                <- how many BYTES the body has
                              <- empty line = end of headers
    hello                     <- body (exactly BODY-LEN bytes)

Why a length instead of an end marker? The body is read by counting bytes, so it can
contain anything (new lines, quotes, Arabic, even "\\n\\n") and needs no escaping.
"""
from protocols import base

def encode(msg:dict) -> bytes:
    """Dictionary -> one CSEN/1.0 frame, as BYTES"""
    body=msg.get("body","").encode("utf-8") #turn the body into bytes bec body-len counts bytes not characters
    lines=["CSEN/1.0"]
    for key,value in msg.items():
        if key=="body": #body after the headers
            continue
        value =str(value)
        if "\n" in value:
            raise ValueError(f"header '{key}' cannot contain a new line")   #the format will break
        lines.append(f"{key.upper().replace('_','-')}:{value}")
    lines.append(f"BODY-LEN:{len(body)}")
    head="\n".join(lines)+"\n\n"    # the blank lines after header
    return head.encode("utf-8")+body   #headers then body as bytes

def decode(data:bytes):
    """Read One Frame from the start of data.Returns (message dictionary, leftover bytes)"""
    head,sep,rest =data.partition(b"\n\n")  #split the headers from the body
    if not sep:
        raise ValueError("incomplete frame:no blank line after headers")    #error if no blank lines found
    lines=head.decode("utf-8").split("\n")
    if lines[0] !="CSEN/1.0":
        raise ValueError("bad or missing version line") #first line is the version
    msg={}
    for line in lines[1:]:
        name,colon,value=line.partition(":")
        if not colon:
            raise ValueError(f"bad header line '{line}'")   # If no colon is found after a header
        msg[name.lower().replace("-","_")]=value
    if "body_len" not in msg:
        raise ValueError("missing BODY-LEN")    #we use the length to know when the body ends 
    try:
        n=int(msg.pop("body_len"))
    except ValueError:
        raise ValueError("BODY-LEN is not a number")
    if n<0 or len(rest)<n:
        raise ValueError(f"truncated body: expected {n} bytes , got {len(rest)}")   #length cant be negative
    if msg.get("type")==base.CHAT:
        msg["body"]=rest[:n].decode("utf-8")
    for field,convert in base.NUMERIC_FIELDS.items():
        if field in msg:
            msg[field]=convert (msg[field])
    base.validate(msg)  #same as A , turn strings into int then use the validation at base then return
    return msg,rest[n:]
