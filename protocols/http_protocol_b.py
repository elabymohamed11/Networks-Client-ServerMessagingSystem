from protocols import base

def encode(msg:dict) -> bytes:
    """Dictionary -> one CSEN/1.0 frame, as BYTES"""
    body=msg.get("body","").encode("utf-8")
    lines=["CSEN/1.0"]
    for key,value in msg.items():
        if key=="body":
            continue
        value =str(value)
        if "\n" in value:
            raise ValueError(f"header '{key}' cannot contain a new line")
        lines.append(f"{key.upper().replace('_','-')}:{value}")
    lines.append(f"BODY-LEN:{len(body)}")
    head="\n".join(lines)+"\n\n"
    return head.encode("utf-8")+body
def decode(data:bytes):
    """Read One Frame from the start of data.Returns (message dictionary, leftover bytes)"""
    head,sep,rest =data.partition(b"\n\n")
    if not sep:
        raise ValueError("incomplete frame:no blank line after headers")
    lines=head.decode("utf-8").split("\n")
    if lines[0] !="CSEN/1.0":
        raise ValueError("bad or missing version line")
    msg={}
    for line in lines[1:]:
        name,colon,value=line.partition(":")
        if not colon:
            raise ValueError(f"bad header line '{line}'")
        msg[name.lower().replace("-","_")]=value
    if "body_len" not in msg:
        raise ValueError("missing BODY-LEN")
    try:
        n=int(msg.pop("body_len"))
    except ValueError:
        raise ValueError("BODY-LEN is not a number")
    if n<0 or len(rest)<n:
        raise ValueError(f"truncated body: expected {n} bytes , got {len(rest)}")
    if msg.get("type")==base.CHAT:
        msg["body"]=rest[:n].decode("utf-8")
    for field,convert in base.NUMERIC_FIELDS.items():
        if field in msg:
            msg[field]=convert (msg[field])
    base.validate(msg)
    return msg,rest[n:]
