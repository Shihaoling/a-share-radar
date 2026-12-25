"""Serve site accounts and the authenticated administration console over a private Unix socket."""
import argparse
from contextlib import closing
import hashlib
import hmac
from http import HTTPStatus
from http.cookies import SimpleCookie, CookieError
from http.server import BaseHTTPRequestHandler
import json
import os
from pathlib import Path
import re
import secrets
from socketserver import UnixStreamServer
import sqlite3
import time
from urllib.parse import urlsplit

import personal_workspace as workspace
import watch_quotes

STATE = Path("/var/lib/ashare-radar-preview/account")
SOCKET = Path("/run/ashare-account/account.sock")
ADMIN_FILES = Path("/srv/ashare-radar-preview/private-admin")
USAGE_SNAPSHOT = STATE.parent/"request-usage/admin-dashboard.json"
VISITORS_SNAPSHOT = STATE.parent/"visitors/admin-visitors.json"
COOKIE = "__Host-ashare_session"
WEEK = 7 * 86400
NAME = re.compile(r"[a-z0-9][a-z0-9_.-]{2,31}", re.ASCII)
TOKEN = re.compile(r"[a-f0-9]{64}", re.ASCII)
FAVORITE_CODES = {
    "sector": re.compile(r"\d{6}(?:\.(?:SH|SZ|SI)|R?\.TI)", re.ASCII),
    "index": re.compile(r"(?:\d{6}\.(?:SH|SZ)|HSI|HKTECH|HKAH|DJI|SPX|IXIC)", re.ASCII),
    "stock": re.compile(r"(?:\d{6}\.(?:SH|SZ|BJ|NQ)|\d{5,6}\.HK)", re.ASCII),
    "fund": re.compile(r"\d{6}\.(?:SH|SZ|OF)", re.ASCII),
}
ADMIN_PAGES = {"/admin/": ("index.html", "text/html; charset=utf-8"),
               "/admin/index.html": ("index.html", "text/html; charset=utf-8"),
               "/admin/admin.js": ("admin.js", "application/javascript"),
               "/admin/scheduler.js": ("scheduler.js", "application/javascript"),
               "/admin/admin.css": ("admin.css", "text/css")}
SCHEMA = """
CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY, username TEXT NOT NULL UNIQUE,
 role TEXT NOT NULL CHECK(role IN ('user','admin')), salt BLOB NOT NULL, password_hash BLOB NOT NULL);
CREATE TABLE IF NOT EXISTS sessions(token BLOB PRIMARY KEY, uid INTEGER NOT NULL REFERENCES users(id),
 expires INTEGER NOT NULL) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS session_expiry ON sessions(expires);
CREATE TABLE IF NOT EXISTS attempts(action TEXT NOT NULL, peer TEXT NOT NULL, username TEXT NOT NULL, stamp INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS attempts_time ON attempts(stamp);
CREATE TABLE IF NOT EXISTS favorites(
 uid INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
 kind TEXT NOT NULL, code TEXT NOT NULL, name TEXT NOT NULL, saved_at INTEGER NOT NULL,
 PRIMARY KEY(uid,kind,code)) WITHOUT ROWID;
"""


class Rejected(Exception):
    def __init__(self, status, code, message):
        self.status, self.code, self.message = status, code, message


def password_hash(password, salt):
    return hashlib.scrypt(password.encode("utf-8"), salt=salt, n=32768, r=8, p=3, maxmem=64*1024*1024)


def session_key(raw):
    return hashlib.sha256(raw.encode("ascii")).digest()


def csrf(raw):
    return hmac.digest(raw.encode("ascii"), b"ashare-account-csrf-v1", "sha256").hex()


def username(value):
    return value.lower() if isinstance(value, str) and value.isascii() else ""


class Accounts:
    def __init__(self, path):
        self.path = path
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with closing(self.db()) as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript(SCHEMA+workspace.SCHEMA)

    def db(self):
        db = sqlite3.connect(self.path, timeout=5)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        return db

    def user(self, raw, now):
        with closing(self.db()) as db:
            row = db.execute("""SELECT username,role FROM sessions JOIN users ON uid=users.id
                WHERE token=? AND expires>?""", (session_key(raw), now)).fetchone()
        return dict(row) if row else None

    def identity(self, raw, now):
        with closing(self.db()) as db:
            row = db.execute("SELECT uid FROM sessions WHERE token=? AND expires>?",
                             (session_key(raw), now)).fetchone()
        return row["uid"] if row else None

    def favorites(self, raw, now, changes=None, *, private=False, edit=None):
        """Check the session and read or update its owner's list in a single transaction."""
        with closing(self.db()) as db, db:
            db.execute("BEGIN IMMEDIATE" if changes is not None or edit is not None else "BEGIN")
            owner = db.execute("""SELECT users.id,username,role FROM sessions JOIN users ON uid=users.id
                WHERE token=? AND expires>?""", (session_key(raw), now)).fetchone()
            if owner is None:
                raise Rejected(401, "login_required", "请登录后收藏。")
            uid = owner["id"]
            for kind, code, name, saved in changes or ():
                if saved:
                    db.execute("""INSERT INTO favorites(uid,kind,code,name,saved_at) VALUES(?,?,?,?,?)
                        ON CONFLICT(uid,kind,code) DO UPDATE SET name=excluded.name""", (uid,kind,code,name,now))
                else:
                    db.execute("DELETE FROM favorites WHERE uid=? AND kind=? AND code=?", (uid,kind,code))
            if edit is not None:
                try:
                    workspace.commit_change(db,uid,edit)
                except workspace.EditConflict:
                    raise Rejected(409,"collection_changed","这条记录已经变更，请重新读取后再保存。") from None
            detail={"annotations":workspace.annotations(db,uid)} if private else {}
            rows = db.execute("""SELECT kind,code,name FROM favorites WHERE uid=?
                ORDER BY saved_at DESC, kind, code""", (uid,))
            return {**session_body({"username":owner["username"], "role":owner["role"]}, raw),
                    "favorites":[dict(row) for row in rows],"workspace":workspace.brief(db,uid),**detail}

    def watch(self, raw, now):
        with closing(self.db()) as db, db:
            db.execute("BEGIN")
            owner=db.execute("""SELECT users.id,username FROM sessions JOIN users ON uid=users.id
                WHERE token=? AND expires>?""",(session_key(raw),now)).fetchone()
            if owner is None:
                raise Rejected(401,"login_required","请先登录。")
            entries=workspace.watch_entries(db,owner["id"])
        # Release the read transaction before touching the market snapshots.
        data=watch_quotes.snapshot(self.path.parent.parent,entries,now)
        return {"owner":owner["username"],**data}

    def admit(self, action, peer, name, now):
        # A forwarding proxy may share one peer across many visitors. Also limit each login name.
        window, per_name, per_peer, total = (900, 8, 120, 360) if action == "login" else (3600, 4, 16, 60)
        with closing(self.db()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("DELETE FROM attempts WHERE stamp<=?", (now-3600,))
            counts = db.execute("""SELECT count(*),count(CASE WHEN peer=? THEN 1 END),
                count(CASE WHEN username=? THEN 1 END) FROM attempts WHERE action=? AND stamp>?""",
                (peer, name, action, now-window)).fetchone()
            if counts[0] >= total or counts[1] >= per_peer or counts[2] >= per_name:
                raise Rejected(429, "rate_limited", "尝试次数过多，请稍后再试。")
            db.execute("INSERT INTO attempts VALUES(?,?,?,?)", (action, peer, name, now))
            db.execute("DELETE FROM sessions WHERE expires<=?", (now,))

    def authenticate(self, action, peer, body, current, now):
        name, password = username(body.get("username")), body.get("password")
        valid = NAME.fullmatch(name) and isinstance(password, str) and 1 <= len(password) <= 128
        if not valid:
            raise Rejected(400, "invalid_credentials", "请检查用户名和密码格式。")
        self.admit(action, peer, name, now)
        with closing(self.db()) as db, db:
            if action == "register":
                if len(password) < 12 or name in {"admin", "administrator"}:
                    raise Rejected(400, "invalid_registration", "用户名不可用，或密码长度不足12个字符。")
                salt = secrets.token_bytes(16)
                digest = password_hash(password, salt)
                try:
                    uid = db.execute("INSERT INTO users(username,role,salt,password_hash) VALUES(?,'user',?,?)",
                                     (name,salt,digest)).lastrowid
                except sqlite3.IntegrityError:
                    raise Rejected(409, "username_taken", "该用户名已被使用。") from None
            else:
                row = db.execute("SELECT id,salt,password_hash FROM users WHERE username=?", (name,)).fetchone()
                digest = password_hash(password, row["salt"] if row else b"unavailable-user")
                if not row or not hmac.compare_digest(digest, row["password_hash"]):
                    raise Rejected(401, "invalid_credentials", "用户名或密码不正确。")
                uid = row["id"]
            fresh = secrets.token_hex(32)
            db.execute("DELETE FROM sessions WHERE token=?", (session_key(current),))
            db.execute("INSERT INTO sessions VALUES(?,?,?)", (session_key(fresh), uid, now+WEEK))
        return fresh

    def logout(self, raw):
        with closing(self.db()) as db, db:
            db.execute("DELETE FROM sessions WHERE token=?", (session_key(raw),))
        return secrets.token_hex(32)

    def bootstrap(self, name, output):
        name = username(name)
        if not NAME.fullmatch(name):
            raise ValueError("管理员用户名无效")
        secret, salt = secrets.token_urlsafe(30), secrets.token_bytes(16)
        digest = password_hash(secret, salt)
        created = False
        try:
            with closing(self.db()) as db, db:
                db.execute("BEGIN IMMEDIATE")
                if db.execute("SELECT 1 FROM users WHERE role='admin' OR username=?", (name,)).fetchone():
                    raise ValueError("管理员或同名账号已存在")
                db.execute("INSERT INTO users(username,role,salt,password_hash) VALUES(?,'admin',?,?)",
                           (name,salt,digest))
                fd = os.open(output, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
                created = True
                with os.fdopen(fd, "w", encoding="utf-8") as stream:
                    stream.write(f"username={name}\npassword={secret}\n")
                    stream.flush()
                    os.fsync(stream.fileno())
        except BaseException:
            if created:
                output.unlink(missing_ok=True)
            raise


def favorite_change(item):
    invalid = Rejected(400, "invalid_favorite", "请从行情页面选择有效的收藏标的。")
    if not isinstance(item, dict) or set(item) != {"kind", "code", "name", "saved"}:
        raise invalid
    kind, code, name, saved = (item[k] for k in ("kind", "code", "name", "saved"))
    if not isinstance(kind, str) or kind not in FAVORITE_CODES or not isinstance(code, str):
        raise invalid
    code = code.strip().upper()
    if not FAVORITE_CODES[kind].fullmatch(code) or type(saved) is not bool or not isinstance(name, str):
        raise invalid
    name = name.strip()
    if not name or len(name) > 200 or any(ord(ch)<32 or 0xd800<=ord(ch)<=0xdfff for ch in name):
        raise invalid
    return kind, code, name, saved


def session_body(user, raw):
    return {"user":user, "authenticated":user is not None, "role":user["role"] if user else None,
            "username":user["username"] if user else None, "csrf_token":csrf(raw)}


class Handler(BaseHTTPRequestHandler):
    server_version = "Ashare"
    sys_version = ""

    def log_message(self, *args):
        pass

    def setup(self):
        super().setup()
        self.connection.settimeout(8)

    def read_post_bytes(self):
        try:
            length = int(self.headers.get("Content-Length", ""))
        except ValueError:
            length = 0
        if not 1 <= length <= 4096:
            raise Rejected(400, "invalid_request", "请求格式有误。")
        return self.rfile.read(length)

    def send(self, status, body=b"", *, content="application/json; charset=utf-8", cookie=None, location=None):
        self.send_response(status)
        self.send_header("Content-Type", content)
        self.send_header("Cache-Control", "no-store, private")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; object-src 'none'; form-action 'self'")
        if cookie:
            self.send_header("Set-Cookie", f"{COOKIE}={cookie}; Path=/; Max-Age={WEEK}; SameSite=Lax; HttpOnly; Secure")
        if location:
            self.send_header("Location", location)
        raw = json.dumps(body, ensure_ascii=False, allow_nan=False).encode() if isinstance(body, dict) else body
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        if self.command != "HEAD" and raw:
            self.wfile.write(raw)

    def post_body(self, raw, payload):
        try:
            origin = urlsplit(self.headers.get("Origin", ""))
            host = self.headers.get("Host", "").lower()
            local = origin.hostname in {"localhost", "127.0.0.1", "::1"}
            origin_ok = (origin.scheme == "https" or origin.scheme == "http" and local) and (
                origin.netloc.lower() == host and origin.hostname and not origin.username and not origin.password
                and not origin.path and not origin.query and not origin.fragment)
        except ValueError:
            origin_ok = False
        token = self.headers.get("X-CSRF-Token", "")
        if not origin_ok or not TOKEN.fullmatch(token) or not hmac.compare_digest(token, csrf(raw)):
            raise Rejected(403, "csrf_required", "登录凭证已过期，请刷新页面再试。")
        if self.headers.get_content_type() != "application/json":
            raise Rejected(415, "json_required", "请求须为JSON。")
        try:
            obj = json.loads(payload.decode("utf-8"))
            if not isinstance(obj, dict):
                raise ValueError
        except (ValueError, RecursionError):
            raise Rejected(400, "invalid_request", "请求格式有误。") from None
        return obj

    def handle_request(self):
        path = urlsplit(self.path).path
        try:
            cookies = SimpleCookie(self.headers.get("Cookie", ""))
            candidate = cookies[COOKIE].value if COOKIE in cookies else ""
        except CookieError:
            candidate = ""
        raw = candidate if TOKEN.fullmatch(candidate) else secrets.token_hex(32)
        accounts, now = self.server.accounts, int(time.time())
        if self.command == "POST":
            # Consume the bounded, proxy-buffered request even when authorization will fail.
            # Closing a Unix socket with unread body bytes can discard its HTTP response.
            payload = self.read_post_bytes()
            if path == "/api/account/collection":
                if accounts.identity(raw,now) is None:
                    raise Rejected(401,"login_required","请先登录。")
                body=self.post_body(raw,payload)
                try:
                    edit=workspace.check_change(body,FAVORITE_CODES)
                except ValueError:
                    raise Rejected(400,"invalid_collection","请检查分组、备注、提醒幅度或总览设置。") from None
                self.send(200,accounts.favorites(raw,now,private=True,edit=edit))
                return
            if path in {"/api/account/favorites", "/api/account/favorites/import"}:
                if accounts.identity(raw, now) is None:
                    raise Rejected(401, "login_required", "请登录后收藏。")
                body = self.post_body(raw, payload)
                if path.endswith("/import"):
                    entries = body.get("sectors")
                    if set(body) != {"sectors"} or not isinstance(entries, list) or not 1 <= len(entries) <= 32:
                        raise Rejected(400, "invalid_favorite", "请检查要导入的自选板块。")
                    changes = [favorite_change({"kind":"sector", "code":pair[0], "name":pair[1], "saved":True})
                               for pair in entries if isinstance(pair, list) and len(pair) == 2]
                    if len(changes) != len(entries):
                        raise Rejected(400, "invalid_favorite", "请检查要导入的自选板块。")
                else:
                    changes = [favorite_change(body)]
                self.send(200, accounts.favorites(raw, now, changes))
                return
            if path == "/api/admin/scheduler":
                self.require_admin(accounts.user(raw, now))
                body = self.post_body(raw, payload)
                if set(body) != {"task_id", "minutes", "revision"}:
                    raise Rejected(400, "invalid_schedule", "请提供任务、暂停时长和当前版本。")
                from schedule_control import ControlConflict, update_control
                try:
                    control = update_control(accounts.path.parent/"schedule-control.json",
                                             body["task_id"], body["minutes"], body["revision"])
                except ControlConflict:
                    raise Rejected(409, "schedule_conflict", "调度设置已变更，请刷新后重试。") from None
                except ValueError:
                    raise Rejected(400, "invalid_schedule", "任务、时长或版本无效。") from None
                self.send(200, control)
                return
            if path == "/api/admin/policy":
                self.require_admin(accounts.user(raw, now))
                body = self.post_body(raw, payload)
                if set(body) != {"limit_60s"}:
                    raise Rejected(400, "invalid_policy", "只接受 limit_60s 字段。")
                from pipeline.request_policy import set_limit
                try:
                    policy = set_limit(body["limit_60s"])
                except ValueError:
                    raise Rejected(400, "invalid_policy", "请检查每分钟请求上限。") from None
                self.send(200, policy)
                return
            if path == "/api/admin/minimax-prompts":
                self.require_admin(accounts.user(raw,now))
                body = self.post_body(raw,payload)
                fields = {"stage","note","revision"}
                if set(body) not in (fields, fields | {"reasoning_effort"}):
                    raise Rejected(400,"invalid_prompt","模型设置请求格式有误。")
                from minimax_prompt_catalog import prompt_item
                from pipeline.minimax_prompts import PromptConflict, save_note
                try:
                    stage = body["stage"]
                    effort = {"reasoning_effort":body["reasoning_effort"]} if "reasoning_effort" in body else {}
                    saved = save_note(accounts.path.parent/"minimax-prompts.json",stage,body["note"],body["revision"],**effort)
                except ValueError:
                    raise Rejected(400,"invalid_prompt","请选择有效环节与思考强度，补充要求最多 800 字。") from None
                except PromptConflict:
                    raise Rejected(409,"prompt_conflict","该环节已在别处更新，请刷新后核对你的内容。") from None
                self.send(200,prompt_item(stage,saved))
                return
            if path not in {"/api/account/login", "/api/account/register", "/api/account/logout"}:
                raise Rejected(404, "not_found", "页面不存在。")
            body = self.post_body(raw, payload)
            action = path.rsplit("/",1)[-1]
            fresh = accounts.logout(raw) if action == "logout" else accounts.authenticate(
                action, self.headers.get("X-Account-Peer", "local"), body, raw, now)
            self.send(200, session_body(accounts.user(fresh, now), fresh), cookie=fresh)
            return
        if path == "/internal/research-assistant/identity" and self.command == "GET":
            self.send(200, {"id": accounts.identity(raw, now)})
            return
        if path == "/api/account/collection":
            self.send(200,accounts.favorites(raw,now,private=True))
            return
        if path == "/api/account/watch":
            self.send(200,accounts.watch(raw,now))
            return
        if path == "/api/account/favorites":
            self.send(200, accounts.favorites(raw, now))
            return
        favorite_query = urlsplit(self.path).query
        if path == "/api/account/session" and favorite_query in {"favorites=1", "favorites=1&guest_cookie=0"}:
            try:
                self.send(200, accounts.favorites(raw, now))
            except Rejected as error:
                if error.status != 401:
                    raise
                self.send(200, {**session_body(None, raw), "favorites":[]}, cookie=raw if raw != candidate and favorite_query == "favorites=1" else None)
            return
        if path == "/api/account/session":
            self.send(200, session_body(accounts.user(raw,now),raw), cookie=raw if raw != candidate else None)
            return
        if path.startswith("/admin/") or path in {"/api/admin/usage","/api/admin/policy","/api/admin/minimax-prompts","/api/admin/scheduler","/api/admin/visitors"}:
            user = accounts.user(raw, now)
            if not user and path in {"/admin/", "/admin/index.html"}:
                self.send(302, location="/account/?next=/admin/")
                return
            self.require_admin(user)
            if path == "/api/admin/scheduler":
                from schedule_control import read_control
                from schedule_status import snapshot
                status = snapshot()
                try:
                    control = read_control(accounts.path.parent/"schedule-control.json")
                except (OSError, ValueError):
                    control = None
                    status = {**status, "stale": True, "unavailable": [*status.get("unavailable", ()), "control"]}
                self.send(200, {**status, "control": control})
                return
            if path == "/api/admin/usage":
                # The metering worker publishes a private, atomic aggregate. Requests to
                # the console never open the collectors' WAL databases.
                usage = json.loads(self.server.usage_snapshot.read_bytes())
                if not isinstance(usage, dict) or usage.get("schema_version") != 1:
                    raise ValueError("invalid usage snapshot")
                self.send(200, usage)
                return
            if path == "/api/admin/policy":
                from pipeline.request_policy import read_policy
                self.send(200, read_policy())
                return
            if path == "/api/admin/minimax-prompts":
                from minimax_prompt_catalog import catalog
                self.send(200,catalog(accounts.path.parent/"minimax-prompts.json"))
                return
            if path == "/api/admin/visitors":
                # The visitor worker publishes an atomic aggregate; the console never
                # opens the access database or the Nginx log directly.
                visitors = json.loads(self.server.visitors_snapshot.read_bytes())
                if not isinstance(visitors, dict) or visitors.get("schema_version") != 1:
                    raise ValueError("invalid visitors snapshot")
                self.send(200, visitors)
                return
            if path in ADMIN_PAGES:
                name, content = ADMIN_PAGES[path]
                self.send(200, (self.server.assets/name).read_bytes(), content=content)
                return
        raise Rejected(404, "not_found", "页面不存在。")

    @staticmethod
    def require_admin(user):
        if not user or user["role"] != "admin":
            raise Rejected(403 if user else 401, "admin_required", "请使用管理员账号登录。")

    def run(self):
        try:
            self.handle_request()
        except Rejected as error:
            self.send(error.status, {"error":error.code, "message":error.message})
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as err:
            print("Account service error:", type(err).__name__, flush=True)
            self.send(HTTPStatus.SERVICE_UNAVAILABLE, {"error":"temporarily_unavailable", "message":"服务暂时不可用，请稍后再试。"})

    do_GET = do_HEAD = do_POST = run


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("serve")
    bootstrap = commands.add_parser("bootstrap-admin")
    bootstrap.add_argument("--username", default="admin")
    bootstrap.add_argument("--credential-file", type=Path, required=True)
    args = parser.parse_args()
    os.umask(0o077)
    accounts = Accounts(STATE/"accounts.sqlite3")
    if args.command == "bootstrap-admin":
        try:
            accounts.bootstrap(args.username, args.credential_file)
        except (OSError, ValueError) as error:
            parser.exit(1, f"Bootstrap failed: {error}\n")
        return
    SOCKET.unlink(missing_ok=True)
    with UnixStreamServer(str(SOCKET), Handler) as server:
        server.accounts, server.assets, server.usage_snapshot = accounts, ADMIN_FILES, USAGE_SNAPSHOT
        server.visitors_snapshot = VISITORS_SNAPSHOT
        os.chmod(SOCKET, 0o660)
        server.serve_forever()


if __name__ == "__main__":
    main()
