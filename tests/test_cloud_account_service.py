from contextlib import closing
from http.client import HTTPConnection
import json
from pathlib import Path
import select
import socket
from socketserver import UnixStreamServer
import sys
from tempfile import TemporaryDirectory
import threading
import types
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT),str(ROOT/"deploy/tencent-preview")]
from account_service import Accounts, COOKIE, Handler


class UnixConnection(HTTPConnection):
    def __init__(self, path):
        super().__init__("localhost", timeout=4)
        self.path = path

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(str(self.path))


class AccountHTTPTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.store = Accounts(self.root/"private/accounts.sqlite3")
        self.socket = self.root/"test.sock"
        server = UnixStreamServer(str(self.socket), Handler)
        server.accounts = self.store
        server.assets = self.root/"admin"
        server.usage_snapshot = self.root/"private/admin-dashboard.json"
        server.visitors_snapshot = self.root/"private/admin-visitors.json"
        server.assets.mkdir()
        (server.assets/"index.html").write_text("private-console")
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval":.01})
        thread.start()
        self.addCleanup(thread.join,2)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.cookie, self.csrf = "", ""
        self.host = "127.0.0.1:18769"
        self.passwd = "test password with spaces"

    def request(self, path, data=None, *, extra=None):
        headers = {"Host":self.host}
        if self.cookie:
            headers["Cookie"] = self.cookie
        body = None
        if data is not None:
            headers.update({"Content-Type":"application/json","Origin":"http://"+self.host,"X-CSRF-Token":self.csrf})
            body = json.dumps(data)
        headers.update(extra or {})
        with closing(UnixConnection(self.socket)) as conn:
            conn.request("POST" if data is not None else "GET", path, body=body, headers=headers)
            response = conn.getresponse()
            status, outgoing, raw = response.status, dict(response.getheaders()), response.read()
        if "Set-Cookie" in outgoing:
            self.cookie = outgoing["Set-Cookie"].split(";")[0]
        result = json.loads(raw) if raw and outgoing["Content-Type"].startswith("application/json") else raw
        if isinstance(result,dict) and "csrf_token" in result:
            self.csrf = result["csrf_token"]
        return status, outgoing, result

    def test_guest_signup_session_rotation_and_no_admin_escalation(self):
        self.assertEqual(self.request("/admin/")[1]["Location"], "/account/?next=/admin/")
        self.assertEqual(self.request("/api/admin/usage")[0],401)
        status, headers, guest = self.request("/api/account/session")
        self.assertIsNone(guest["user"])
        self.assertEqual(status,200)
        for value in (COOKIE+"=", "HttpOnly", "Secure", "SameSite=Lax", "Path=/"):
            self.assertIn(value, headers["Set-Cookie"])
        old_guest = self.cookie
        creds = {"username":"Reader", "password":self.passwd, "role":"admin"}
        self.assertEqual(self.request("/api/account/register", creds,extra={"Origin":"https://other.example"})[0],403)
        self.assertEqual(self.request("/api/account/register", creds,extra={"Origin":"http://127.0.0.1:8769"})[0],403)
        self.assertEqual(self.request("/api/account/register", creds,extra={"X-CSRF-Token":""})[0],403)
        self.assertEqual(self.request("/api/account/register", creds)[2]["user"], {"username":"reader","role":"user"})
        self.assertNotEqual(self.cookie, old_guest)
        self.assertEqual(self.request("/admin/")[0],403)
        self.assertEqual(self.request("/api/admin/policy", {"limit_60s":20})[0],403)
        authenticated = self.cookie
        self.assertIsNone(self.request("/api/account/logout",{})[2]["user"])
        self.cookie = authenticated
        self.assertIsNone(self.request("/api/account/session")[2]["user"])
        with closing(self.store.db()) as db, db:
            self.assertNotEqual(self.passwd.encode(), db.execute("SELECT password_hash FROM users").fetchone()[0])

    def test_favorites_are_idempotent_private_and_persist_through_login(self):
        api = "/api/account/favorites"
        favorite = {"kind":"fund", "code":"510300.sh", "name":"沪深300ETF", "saved":True}
        self.assertEqual(self.request(api)[0], 401)
        self.assertEqual(self.request("/api/account/session?favorites=1")[2]["favorites"], [])
        self.assertEqual(self.request(api, favorite)[0], 401)
        account = {"username":"member-a","password":self.passwd}
        self.request("/api/account/register", account)
        def save(entry):
            status, headers, result = self.request(api, entry)
            self.assertEqual(status, 200, result)
            self.assertIn("private", headers["Cache-Control"])
            return result["favorites"]

        self.assertEqual(save(favorite), [{"kind":"fund","code":"510300.SH","name":"沪深300ETF"}])
        self.assertEqual(len(save(favorite)), 1)
        for kind, code in [("sector","881121R.TI"), ("sector","801010.SI"), ("index","HSI"),
                           ("index","000001.SH"),("stock","600000.SH"),("stock","00700.HK"),("fund","000001.OF")]:
            save(dict(favorite, kind=kind, code=code, name=code))
        self.assertEqual(self.request(api, dict(favorite, uid=2))[0], 400)
        self.assertEqual(self.request(api, dict(favorite, code="invalid"))[0], 400)
        self.assertEqual(self.request(api, favorite,extra={"X-CSRF-Token":"bad"})[0], 403)
        self.assertEqual(self.request(api, favorite,extra={"Origin":"https://elsewhere.example"})[0], 403)
        self.assertEqual(self.request(api+"/import", {"sectors":[["801010.SI","农林牧渔"],["801020.SI","采掘"] ]})[0],200)
        self.assertEqual(self.request(api+"/import", {"sectors":[["801022.SI","A"],["BAD","B"] ]})[0],400)
        self.assertEqual(len(self.request(api)[2]["favorites"]),9)
        self.request("/api/account/logout", {})
        self.request("/api/account/register",dict(account,username="member-b"))
        self.assertEqual(self.request(api)[2]["favorites"],[])
        self.assertEqual(save(dict(favorite,saved=False)),[])
        self.assertEqual(len(save(dict(favorite,name="B的收藏"))),1)
        self.request("/api/account/logout",{})
        self.request("/api/account/login", account)
        self.assertEqual(len(self.request("/api/account/session?favorites=1")[2]["favorites"]),9)
        self.assertEqual(len(save(dict(favorite,saved=False))),8)
        self.assertEqual(len(save(dict(favorite,saved=False))),8)

    def test_background_star_check_never_creates_or_replaces_guest_cookie(self):
        status,headers,body=self.request("/api/account/session?favorites=1&guest_cookie=0")
        self.assertEqual(status,200)
        self.assertEqual(body["favorites"],[])
        self.assertNotIn("Set-Cookie",headers)
        self.assertNotIn("annotations",body)
        self.assertNotIn("workspace",body)
        self.assertFalse(self.cookie)
        self.assertIn("Set-Cookie",self.request("/api/account/session?favorites=1")[1])

    def test_collection_settings_are_private_versioned_and_removed_with_star(self):
        details,watch="/api/account/collection","/api/account/watch"
        star="/api/account/favorites"
        for path in (details,watch):
            self.assertEqual(self.request(path)[0],401)
        user={"username":"reader-one","password":self.passwd}
        self.request("/api/account/session")
        self.request("/api/account/register",user)
        value={"kind":"index","code":"000001.SH","folder":"宽基","note":"个人观察\\n只对当前用户可见",
               "threshold":2.5,"pinned":True,"revision":""}
        favorite={"kind":"index","code":"000001.SH","name":"上证指数","saved":True}
        self.assertEqual(self.request(details,value)[0],409)
        self.request(star,favorite)
        self.assertEqual(self.request(details,value,extra={"X-CSRF-Token":"bad"})[0],403)
        self.assertEqual(self.request(details,value,extra={"Origin":"https://elsewhere.example"})[0],403)
        for bad in (dict(value,uid=1),dict(value,threshold=True),dict(value,threshold=0),
                    dict(value,threshold=1.235),dict(value,note="x"*401),dict(value,folder="a\nb"),
                    dict(value,pinned="1"),dict(value,kind="fund",code="000001.OF")):
            self.assertEqual(self.request(details,bad)[0],400,bad)
        status,headers,body=self.request(details,value)
        self.assertEqual(status,200)
        self.assertIn("no-store",headers["Cache-Control"])
        self.assertEqual(body["annotations"][0]["note"],value["note"])
        self.assertTrue(body["annotations"][0]["revision"])
        self.assertEqual(self.request(details,dict(value,note="stale"))[0],409)
        self.assertEqual(self.request(details)[2]["annotations"][0]["note"],value["note"])
        for path in (star,watch,"/api/account/session?favorites=1","/api/account/session?favorites=1&guest_cookie=0"):
            payload=self.request(path)[2]
            self.assertNotIn("annotations",payload)
            self.assertNotIn("个人观察",json.dumps(payload,ensure_ascii=False))
        public=self.request(watch)[2]
        self.assertEqual(len(public["entries"]),1)
        self.assertFalse(public["entries"][0]["triggered"])
        self.assertEqual(public["entries"][0]["threshold"],2.5)
        self.assertEqual(public["owner"],user["username"])
        # Saving an existing star is idempotent. Removing it cascades.
        self.request(star,favorite)
        self.assertEqual(self.request(details)[2]["annotations"],body["annotations"])
        self.request("/api/account/logout",{})
        self.request("/api/account/register",dict(user,username="reader-two"))
        self.request(star,favorite)
        self.assertFalse(self.request(watch)[2]["entries"])
        self.assertEqual(self.request(details)[2]["annotations"],[])
        self.assertEqual(self.request(details,body["annotations"][0])[0],409)
        self.request("/api/account/logout",{})
        self.request("/api/account/login",user)
        self.assertEqual(self.request(details)[2]["annotations"],body["annotations"])
        self.request(star,dict(favorite,saved=False))
        self.assertEqual(self.request(details)[2]["annotations"],[])
        self.request(star,favorite)
        self.assertEqual(self.request(details,body["annotations"][0])[0],409)

    def test_overview_layout_allowlist_and_session(self):
        path="/api/account/collection"
        self.request("/api/account/session")
        user={"username":"my-layout","password":self.passwd}
        self.request("/api/account/register",user)
        default=self.request(path)[2]["workspace"]["layout"]
        order=default["order"][::-1]
        value={"layout":{"order":order,"hidden":["trend"]},"revision":""}
        for malformed in ({"order":["news"]},{"order":order[:-1],"hidden":[]},
                          {"order":order,"hidden":["trend","trend"]},{"order":order,"hidden":["admin"]},
                          {"order":order,"hidden":["reading"],"uid":8}):
            self.assertEqual(self.request(path,dict(value,layout=malformed))[0],400)
        self.assertEqual(self.request(path,value)[0],200)
        self.assertEqual(self.request(path,value)[0],409)
        receipt=self.request("/api/account/session?favorites=1&guest_cookie=0")[2]["workspace"]
        self.assertEqual(receipt["layout"],value["layout"])
        self.request("/api/account/logout",{})
        self.assertNotIn("workspace",self.request("/api/account/session?favorites=1")[2])
        self.request("/api/account/register",dict(user,username="my-layout-2"))
        self.assertEqual(self.request(path)[2]["workspace"]["layout"],default)
        self.request("/api/account/logout",{})
        self.request("/api/account/login",user)
        self.assertEqual(self.request(path)[2]["workspace"],receipt)
        self.assertEqual(self.request(path,dict(layout=default,revision=receipt["revision"]))[0],200)

    def test_concurrent_favorites_do_not_replace_each_other(self):
        self.request("/api/account/session")
        self.request("/api/account/register", {"username":"threads","password":self.passwd})
        raw = self.cookie.split("=",1)[1]
        from concurrent.futures import ThreadPoolExecutor
        from time import time as now
        def save(n):
            self.store.favorites(raw, int(now()), [("stock", f"{600000+n:06d}.SH",str(n),True)])
        with ThreadPoolExecutor(max_workers=6) as pool:
            list(pool.map(save, [*range(12),*range(12)]))
        self.assertEqual(len(self.request("/api/account/favorites")[2]["favorites"]),12)

    def test_private_admin_bootstrap_and_administrator_endpoints(self):
        output = self.root/"credentials"
        self.store.bootstrap("admin",output)
        self.assertEqual(output.stat().st_mode & 0o777, 0o600)
        first = output.read_text()
        with self.assertRaises(ValueError):
            self.store.bootstrap("second_admin",output)
        self.assertEqual(output.read_text(),first)
        secret = first.split("password=")[1].strip()
        self.request("/api/account/session")
        creds = {"username":"admin","password":secret}
        self.host = "preview.example:8443"
        self.assertEqual(self.request("/api/account/login",creds)[0],403)
        self.assertEqual(self.request("/api/account/login",creds,extra={"Origin":"https://"+self.host})[2]["role"],"admin")
        self.assertEqual(self.request("/admin/")[2],b"private-console")
        self.assertEqual(self.request("/admin/unlisted.txt")[0],404)
        policy = types.ModuleType("pipeline.request_policy")
        policy.read_policy = lambda: {"limit_60s":100}
        policy.set_limit = lambda n: {"limit_60s":n}
        self.assertEqual(self.request("/api/admin/usage")[0],503)
        (self.root/"private/admin-dashboard.json").write_text(json.dumps({"schema_version":1}))
        with patch.dict(sys.modules, {"pipeline.request_policy":policy}):
            self.assertEqual(self.request("/api/admin/usage")[2], {"schema_version":1})
            self.assertEqual(self.request("/api/admin/policy")[2], {"limit_60s":100})
            origin = {"Origin":"https://"+self.host}
            self.assertEqual(self.request("/api/admin/policy", {"limit_60s":12,"extra":1},extra=origin)[0],400)
            self.assertEqual(self.request("/api/admin/policy", {"limit_60s":12},extra=origin)[2],{"limit_60s":12})

    def test_visitor_snapshot_is_admin_only_and_schema_checked(self):
        self.assertEqual(self.request("/api/admin/visitors")[0],401)
        output = self.root/"credentials"
        self.store.bootstrap("admin",output)
        secret = output.read_text().split("password=")[1].strip()
        self.request("/api/account/session")
        self.host = "preview.example:8443"
        self.request("/api/account/login",{"username":"admin","password":secret},
                     extra={"Origin":"https://"+self.host})
        self.assertEqual(self.request("/api/admin/visitors")[0],503)
        self.root.joinpath("private/admin-visitors.json").write_text(json.dumps({"schema_version":1,"totals":{}}))
        status, _, result = self.request("/api/admin/visitors")
        self.assertEqual(status,200)
        self.assertEqual(result["schema_version"],1)

    def test_attempts_persist_and_first_admin_cannot_be_reserved_publicly(self):
        self.request("/api/account/session")
        self.assertEqual(self.request("/api/account/register",{"username":"admin","password":self.passwd})[0],400)
        creds = {"username":"reader","password":self.passwd}
        for _ in range(8):
            self.assertEqual(self.request("/api/account/login", creds)[0],401)
        self.assertEqual(self.request("/api/account/login", creds)[0],429)
        with closing(self.store.db()) as db, db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM users").fetchone()[0],0)

    def test_rejected_post_consumes_the_separately_sent_body(self):
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
            client.settimeout(2)
            client.connect(str(self.socket))
            client.sendall(b"POST /api/account/login HTTP/1.1\r\nHost: localhost\r\n"
                           b"Content-Type: application/json\r\nContent-Length: 2\r\n\r\n")
            self.assertFalse(select.select([client], [], [], .05)[0])
            client.sendall(b"{}")
            with client.makefile("rb") as incoming:
                response = incoming.read()
            self.assertIn(b"403 Forbidden", response)
            self.assertIn(b"csrf_required", response)
