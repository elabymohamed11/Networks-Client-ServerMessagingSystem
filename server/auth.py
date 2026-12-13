import hashlib, hmac, os, secrets, sqlite3
from server import database as db


# Turns password + salt into a scrambled value that can't be reversed.
# scrypt is slow on purpose, so guessing many passwords is expensive.
def _hash(password, salt):
    return hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1)


# Saves the username, a random salt and the hash. Never the password.
def register(username, password):
    username = username.strip()
    if not username or not password or db.group_exists(username):
        return False
    salt = os.urandom(16)                    # random "salt": same password, different hash
    try:
        db.conn.execute("INSERT INTO users VALUES(?,?,?)", (username, salt, _hash(password, salt)))
        db.conn.commit()
        return True
    except sqlite3.IntegrityError:           # name already taken
        return False


# Hash what was typed with the SAME salt and compare the two hashes.
def check_login(username, password):
    row = db.conn.execute("SELECT * FROM users WHERE username=?", (username,)).fetchone()
    if not row:
        return False
    return hmac.compare_digest(_hash(password, row["salt"]), row["pw_hash"])


# A random 'entry ticket' given at login. Saved in the database,
# so it still works after a server restart.
def create_token(username):
    token = secrets.token_hex(16)
    db.conn.execute("INSERT INTO tokens VALUES(?,?)", (token, username))  # remember who owns it
    db.conn.commit()
    return token


# Which user owns this ticket? None means not logged in.
def user_for_token(token):
    row = db.conn.execute("SELECT username FROM tokens WHERE token=?", (token,)).fetchone()
    return row["username"] if row else None