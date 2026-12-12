import hashlib
import hmac
import os
from pathlib import Path
import secrets
import sqlite3
import threading
import time

from protocols import base

DEFAULT_DB_PATH = Path(__file__).resolve().parent.parent / "Database" / "chat.db"

_lock = threading.RLock()
conn: sqlite3.Connection = None  # type: ignore[assignment]


def init_db(db_path: str | None = None) -> None:
    """Open (or reopen) the SQLite database and ensure all tables exist."""
    global conn
    path = Path(db_path or os.environ.get("CHAT_DB_PATH", str(DEFAULT_DB_PATH)))
    path.parent.mkdir(parents=True, exist_ok=True)
    with _lock:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass
        conn = sqlite3.connect(str(path), check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=FULL")
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS users(
                username TEXT PRIMARY KEY,
                salt BLOB,
                pw_hash BLOB
            );
            CREATE TABLE IF NOT EXISTS members(
                grp TEXT,
                username TEXT,
                PRIMARY KEY(grp, username)
            );
            CREATE TABLE IF NOT EXISTS messages(
                seq INTEGER PRIMARY KEY AUTOINCREMENT,   -- 1, 2, 3... given by the database
                id TEXT UNIQUE,                          -- unique id made by the sender (stops duplicates)
                sender TEXT,
                recipient TEXT,                          -- recipient = a username OR a group name
                is_group INTEGER,
                body TEXT,
                ts REAL
            );
            CREATE TABLE IF NOT EXISTS tokens(
                token TEXT PRIMARY KEY,
                username TEXT
            );
            """
        )
        for col in ("kind TEXT DEFAULT 'chat'", "deleted INTEGER DEFAULT 0"):
            try:
                conn.execute(f"ALTER TABLE messages ADD COLUMN {col}")
            except sqlite3.OperationalError:
                pass
        conn.commit()


init_db()


# ---------- users ----------
def _hash(password: str, salt: bytes) -> bytes:
    return hashlib.scrypt(password.encode("utf-8"), salt=salt, n=2**14, r=8, p=1)


def register(username: str, password: str) -> bool:
    username = username.strip().lower()
    if not username or not password or group_exists(username):
        return False
    salt = os.urandom(16)  # random salt: same password produces different hash
    with _lock:
        try:
            conn.execute(
                "INSERT INTO users VALUES(?,?,?)",
                (username, salt, _hash(password, salt)),
            )
            conn.commit()
            return True
        except sqlite3.IntegrityError:  # name already taken
            return False


def check_login(username: str, password: str) -> bool:
    with _lock:
        row = conn.execute(
            "SELECT * FROM users WHERE username=?", (username,)
        ).fetchone()
    if not row:
        return False
    return hmac.compare_digest(_hash(password, row["salt"]), row["pw_hash"])


def create_token(username: str) -> str:
    token = secrets.token_hex(16)
    with _lock:
        conn.execute("INSERT INTO tokens VALUES(?,?)", (token, username))
        conn.commit()
    return token


def user_for_token(token: str) -> str | None:
    if not token:
        return None
    with _lock:
        row = conn.execute(
            "SELECT username FROM tokens WHERE token=?", (token,)
        ).fetchone()
    return row["username"] if row else None


def user_exists(name: str) -> bool:
    with _lock:
        return (
            conn.execute(
                "SELECT 1 FROM users WHERE username=?", (name,)
            ).fetchone()
            is not None
        )


def list_users() -> list[str]:
    with _lock:
        return [
            r["username"]
            for r in conn.execute("SELECT username FROM users ORDER BY username")
        ]


# ---------- groups ----------
def group_exists(name: str) -> bool:
    with _lock:
        return (
            conn.execute(
                "SELECT 1 FROM members WHERE grp=?", (name,)
            ).fetchone()
            is not None
        )


def is_member(grp: str, user: str) -> bool:
    with _lock:
        return (
            conn.execute(
                "SELECT 1 FROM members WHERE grp=? AND username=?", (grp, user)
            ).fetchone()
            is not None
        )


def create_group(name: str, members: list[str]) -> None:
    with _lock:
        for m in members:
            conn.execute("INSERT OR IGNORE INTO members VALUES(?,?)", (name, m))
        conn.commit()


def groups_of(user: str) -> list[str]:
    with _lock:
        return [
            r["grp"]
            for r in conn.execute(
                "SELECT grp FROM members WHERE username=? ORDER BY grp", (user,)
            )
        ]


def group_members(grp: str) -> list[str]:
    with _lock:
        return [
            r["username"]
            for r in conn.execute(
                "SELECT username FROM members WHERE grp=? ORDER BY username",
                (grp,),
            )
        ]


# ---------- messages ----------
def save_message(msg_id: str, sender: str, to: str, is_group: bool, body: str):
    """Store a message. Returns (row, is_new). The same id twice is stored only once."""
    with _lock:
        row = conn.execute(
            "SELECT * FROM messages WHERE id=?", (msg_id,)
        ).fetchone()
        if row:
            return row, False
        conn.execute(
            "INSERT INTO messages(id,sender,recipient,is_group,body,ts) VALUES(?,?,?,?,?,?)",
            (msg_id, sender, to, int(is_group), body, time.time()),
        )
        conn.commit()  # saved on disk BEFORE we acknowledge
        row = conn.execute(
            "SELECT * FROM messages WHERE id=?", (msg_id,)
        ).fetchone()
        return row, True


def row_to_msg(row) -> dict:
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
        msg["client_msg_id"] = row["body"]  # a delete event stores the target id in body
    else:
        msg["type"] = base.CHAT
        msg["body"] = row["body"]
    return msg


def who_gets(row) -> set[str]:
    """Which usernames should receive this message."""
    if row["is_group"]:
        with _lock:
            return {
                r["username"]
                for r in conn.execute(
                    "SELECT username FROM members WHERE grp=?",
                    (row["recipient"],),
                )
            }
    return {row["sender"], row["recipient"]}


def delete_message(msg_id: str, user: str):
    """Returns (event_row, is_new, error). Only the sender may delete."""
    with _lock:
        row = conn.execute(
            "SELECT * FROM messages WHERE id=? AND kind='chat'", (msg_id,)
        ).fetchone()
        if not row:
            return None, False, "unknown_message"
        if row["sender"] != user:
            return None, False, "not_yours"
        ev_id = "del:" + msg_id
        ev = conn.execute(
            "SELECT * FROM messages WHERE id=?", (ev_id,)
        ).fetchone()
        if ev:
            return ev, False, None  # already deleted: retry is harmless
        conn.execute(
            "UPDATE messages SET deleted=1, body='' WHERE id=?", (msg_id,)
        )  # erase the text
        conn.execute(
            "INSERT INTO messages(id,sender,recipient,is_group,body,ts,kind) VALUES(?,?,?,?,?,?,'delete')",
            (ev_id, user, row["recipient"], row["is_group"], msg_id, time.time()),
        )
        conn.commit()
        ev = conn.execute(
            "SELECT * FROM messages WHERE id=?", (ev_id,)
        ).fetchone()
        return ev, True, None


def messages_since(user: str, last_seq: int) -> list[dict]:
    """Everything this user may see with seq > last_seq (used for sync and history)."""
    q = """SELECT * FROM messages WHERE seq > ? AND deleted=0 AND (
              (is_group=0 AND (sender=? OR recipient=?))
           OR (is_group=1 AND recipient IN (SELECT grp FROM members WHERE username=?)))
           ORDER BY seq"""
    with _lock:
        rows = conn.execute(q, (last_seq, user, user, user)).fetchall()
    return [row_to_msg(r) for r in rows]
