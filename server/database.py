import sqlite3, os, hashlib, hmac, time

conn = sqlite3.connect("chat.db", check_same_thread=False)
conn.row_factory = sqlite3.Row
conn.execute("""
CREATE TABLE IF NOT EXISTS users(username TEXT PRIMARY KEY, salt BLOB, pw_hash BLOB);
CREATE TABLE IF NOT EXISTS members(grp TEXT, username TEXT, PRIMARY KEY(grp, username));
CREATE TABLE IF NOT EXISTS messages(
    seq INTEGER PRIMARY KEY AUTOINCREMENT,   -- 1, 2, 3... given by the database
    id TEXT UNIQUE,                          -- unique id made by the sender (stops duplicates)
    sender TEXT, recipient TEXT,             -- recipient = a username OR a group name
    is_group INTEGER, body TEXT, ts REAL);""")