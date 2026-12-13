import sqlite3, os, hashlib, hmac, time
from pathlib import Path
import secrets
from protocols import base

DB_PATH = Path(__file__).resolve().parent.parent / "Database" / "chat.db"
DB_PATH.parent.mkdir(parents=True, exist_ok=True)

conn = sqlite3.connect(str(DB_PATH), check_same_thread=False)
conn.row_factory = sqlite3.Row
conn.executescript("""      
CREATE TABLE IF NOT EXISTS users(username TEXT PRIMARY KEY, salt BLOB, pw_hash BLOB);
CREATE TABLE IF NOT EXISTS members(grp TEXT, username TEXT, PRIMARY KEY(grp, username));
CREATE TABLE IF NOT EXISTS messages(
    seq INTEGER PRIMARY KEY AUTOINCREMENT,   -- 1, 2, 3... given by the database
    id TEXT UNIQUE,                          -- unique id made by the sender (stops duplicates)
    sender TEXT, recipient TEXT,             -- recipient = a username OR a group name
    is_group INTEGER, body TEXT, ts REAL);
    CREATE TABLE IF NOT EXISTS tokens(token TEXT PRIMARY KEY, username TEXT);
""")

for col in ("kind TEXT DEFAULT 'chat'", "deleted INTEGER DEFAULT 0"):
    try:
        conn.execute(f"ALTER TABLE messages ADD COLUMN {col}")
    except sqlite3.OperationalError:
        pass
conn.commit()

# ---------- users ----------
def _hash(password, salt):
    return hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1)

def register(username, password):
    username = username.strip()
    if not username or not password or group_exists(username):
        return False
    salt = os.urandom(16)                    # random "salt": same password, different hash
    try:
        conn.execute("INSERT INTO users VALUES(?,?,?)", (username, salt, _hash(password, salt)))
        conn.commit()
        return True
    except sqlite3.IntegrityError:           # name already taken
        return False

def check_login(username, password):
    row = conn.execute("SELECT * FROM users WHERE username=?", (username,)).fetchone()
    if not row:
        return False
    return hmac.compare_digest(_hash(password, row["salt"]), row["pw_hash"])
def create_token(username):
    token = secrets.token_hex(16)
    conn.execute("INSERT INTO tokens VALUES(?,?)", (token, username))  # remember who owns it
    conn.commit()
    return token

def user_for_token(token):
    row = conn.execute("SELECT username FROM tokens WHERE token=?", (token,)).fetchone()
    return row["username"] if row else None

def user_exists(name):
    return conn.execute("SELECT 1 FROM users WHERE username=?", (name,)).fetchone() is not None

def list_users():
    return [r["username"] for r in conn.execute("SELECT username FROM users ORDER BY username")]

# ---------- groups ----------
def group_exists(name):
    return conn.execute("SELECT 1 FROM members WHERE grp=?", (name,)).fetchone() is not None

def is_member(grp, user):
    return conn.execute("SELECT 1 FROM members WHERE grp=? AND username=?", (grp, user)).fetchone() is not None

def create_group(name, members):
    for m in members:
        conn.execute("INSERT OR IGNORE INTO members VALUES(?,?)", (name, m))
    conn.commit()

def groups_of(user):
    return [r["grp"] for r in conn.execute("SELECT grp FROM members WHERE username=? ORDER BY grp", (user,))]

# ---------- messages ----------
def save_message(msg_id, sender, to, is_group, body):
    """Store a message. Returns (row, is_new). The same id twice is stored only once."""
    row = conn.execute("SELECT * FROM messages WHERE id=?", (msg_id,)).fetchone()
    if row:
        return row, False
    conn.execute("INSERT INTO messages(id,sender,recipient,is_group,body,ts) VALUES(?,?,?,?,?,?)",
                 (msg_id, sender, to, int(is_group), body, time.time()))
    conn.commit()                            # saved on disk BEFORE we acknowledge
    row = conn.execute("SELECT * FROM messages WHERE id=?", (msg_id,)).fetchone()
    return row, True

def row_to_msg(row):
    """Turn one database row into a CHAT or DELETE dict that uses base.py field names."""
    msg = {
        "seq_id": row["seq"],
        "client_msg_id": row["id"],
        "sender": row["sender"],
        "recipient": row["recipient"],
        "chat_type": "group" if row["is_group"] else "direct",
        "ts": row["ts"],
    }
    if row["kind"] == "delete":
        msg["type"] = base.DELETE
        msg["client_msg_id"] = row["body"]        # a delete event stores the target id in body
    else:
        msg["type"] = base.CHAT
        msg["body"] = row["body"]
    return msg

def who_gets(row):
    """Which usernames should receive this message."""
    if row["is_group"]:
        return {r["username"] for r in conn.execute("SELECT username FROM members WHERE grp=?", (row["recipient"],))}
    return {row["sender"], row["recipient"]}

def delete_message(msg_id, user):
    """Returns (event_row, is_new, error). Only the sender may delete."""
    row = conn.execute("SELECT * FROM messages WHERE id=? AND kind='chat'", (msg_id,)).fetchone()
    if not row:
        return None, False, "unknown_message"
    if row["sender"] != user:
        return None, False, "not_yours"
    ev_id = "del:" + msg_id
    ev = conn.execute("SELECT * FROM messages WHERE id=?", (ev_id,)).fetchone()
    if ev:
        return ev, False, None                    # already deleted: retry is harmless
    conn.execute("UPDATE messages SET deleted=1, body='' WHERE id=?", (msg_id,))   # erase the text
    conn.execute("INSERT INTO messages(id,sender,recipient,is_group,body,ts,kind) VALUES(?,?,?,?,?,?,'delete')",
                 (ev_id, user, row["recipient"], row["is_group"], msg_id, time.time()))
    conn.commit()
    ev = conn.execute("SELECT * FROM messages WHERE id=?", (ev_id,)).fetchone()
    return ev, True, None

def messages_since(user, last_seq):
    """Everything this user may see with seq > last_seq (used for sync and history)."""
    q = """SELECT * FROM messages WHERE seq > ? AND deleted=0 AND (
              (is_group=0 AND (sender=? OR recipient=?))
           OR (is_group=1 AND recipient IN (SELECT grp FROM members WHERE username=?)))
           ORDER BY seq"""
    return [row_to_msg(r) for r in conn.execute(q, (last_seq, user, user, user))]