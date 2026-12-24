import hashlib, json, os, re, secrets, sqlite3, threading, time
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from pathlib import Path

MENU = {"tea": ("Tea", 15), "tea2": ("2 teas", 30), "milk": ("Milk", 20), "snack": ("Snack", 10)}
WINDOW = int(os.getenv("WINDOW_SECONDS", "300"))

class Stall:
    def __init__(self, path="pakkapay.db", clock=time.time):
        self.clock, self.lock, self.beat = clock, threading.RLock(), 0
        self.fails = {}
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
        CREATE TABLE IF NOT EXISTS stalls(id INTEGER PRIMARY KEY, phone TEXT UNIQUE, name TEXT, owner TEXT, upi TEXT, salt BLOB, pin BLOB);
        CREATE TABLE IF NOT EXISTS orders(id INTEGER PRIMARY KEY, stall INT, day TEXT, token INT, ref TEXT UNIQUE,
          item TEXT, amount INT, created REAL, status TEXT, received INT DEFAULT 0, claimed INT DEFAULT 0);
        CREATE TABLE IF NOT EXISTS feed(utr TEXT PRIMARY KEY, ref TEXT, amount INT, at REAL, result TEXT);
        CREATE TABLE IF NOT EXISTS rejects(utr TEXT, ref TEXT, at REAL, reason TEXT);""")

    def register(self, phone, pin, name, owner, upi):
        if not (re.fullmatch(r"\d{10}", phone) and re.fullmatch(r"\d{4,6}", pin)
                and name.strip() and owner.strip() and re.fullmatch(r"[\w.-]+@\w+", upi)):
            raise ValueError("bad details")
        salt = secrets.token_bytes(16)
        with self.lock, self.db:
            try:
                self.db.execute("INSERT INTO stalls(phone,name,owner,upi,salt,pin) VALUES(?,?,?,?,?,?)",
                    (phone, name[:40], owner[:40], upi, salt, hashlib.pbkdf2_hmac("sha256", pin.encode(), salt, 100000)))
            except sqlite3.IntegrityError:
                raise ValueError("phone already registered")

    def login(self, phone, pin):
        """Returns the stall id, or None. Five wrong PINs lock that phone for a minute."""
        with self.lock:
            count, since = self.fails.get(phone, (0, 0))
            if count >= 5 and self.clock() - since < 60: return None
            s = self.db.execute("SELECT * FROM stalls WHERE phone=?", (phone,)).fetchone()
            if s and secrets.compare_digest(s["pin"], hashlib.pbkdf2_hmac("sha256", pin.encode(), s["salt"], 100000)):
                self.fails.pop(phone, None); return s["id"]
            self.fails[phone] = (1 if count >= 5 else count + 1, self.clock()); return None

    def online(self):
        return self.clock() - self.beat < 15

    def new_order(self, stall, key):
        item, amount = MENU[key]
        with self.lock, self.db:
            now = self.clock()
            day = time.strftime("%Y%m%d", time.localtime(now))
            token = self.db.execute("SELECT COALESCE(MAX(token),0)+1 FROM orders WHERE stall=? AND day=?", (stall, day)).fetchone()[0]
            ref = f"SEL{day}{token:04d}{secrets.token_hex(2).upper()}"
            self.db.execute("INSERT INTO orders(stall,day,token,ref,item,amount,created,status) VALUES(?,?,?,?,?,?,?,'waiting')",
                            (stall, day, token, ref, item, amount, now))
            return ref

    def bank_entry(self, utr, ref, amount, at=None):
        """The only path that can mark an order paid. Amount is whole rupees."""
        if not utr or not isinstance(amount, int) or amount <= 0:
            raise ValueError("bad entry")
        with self.lock, self.db:
            at = self.clock() if at is None else float(at)
            if self.db.execute("SELECT 1 FROM feed WHERE utr=?", (utr,)).fetchone():
                return self._reject(utr, ref, "duplicate transaction")
            o = self.db.execute("SELECT * FROM orders WHERE ref=?", (ref,)).fetchone()
            if o is None:
                result = "unmatched"
            elif o["status"] in ("paid", "late", "wrong"):
                result = "reference already used"
            elif at < o["created"] - 5:
                result = "older than the order"
            else:
                total = o["received"] + amount
                if at - o["created"] > WINDOW: result = "late"
                elif total < o["amount"]: result = "short"
                elif total > o["amount"]: result = "wrong"
                else: result = "paid"
                self.db.execute("UPDATE orders SET status=?, received=? WHERE ref=?", (result, total, ref))
            self.db.execute("INSERT INTO feed VALUES(?,?,?,?,?)", (utr, ref, amount, at, result))
            if result in ("reference already used", "older than the order"):
                self._reject(utr, ref, result)
            return result

    def _reject(self, utr, ref, reason):
        self.db.execute("INSERT INTO rejects VALUES(?,?,?,?)", (utr, ref, self.clock(), reason))
        return reason

    def claim(self, stall, ref):
        with self.lock, self.db:
            self.db.execute("UPDATE orders SET claimed=1 WHERE ref=? AND stall=? AND status!='paid'", (ref, stall))

    def state(self, stall):
        with self.lock, self.db:
            now, online = self.clock(), self.online()
            if online:  # never call someone unpaid while the feed is down
                self.db.execute("UPDATE orders SET status='notfound' WHERE status IN('waiting','short') AND ?-created>?", (now, WINDOW))
            day = time.strftime("%Y%m%d", time.localtime(now))
            rows = [dict(r) for r in self.db.execute("SELECT * FROM orders WHERE stall=? AND day=? ORDER BY id DESC", (stall, day))]
            rej = [dict(r) for r in self.db.execute("SELECT * FROM rejects WHERE ref IN (SELECT ref FROM orders WHERE stall=?) ORDER BY at DESC LIMIT 5", (stall,))]
            me = dict(self.db.execute("SELECT name,upi FROM stalls WHERE id=?", (stall,)).fetchone())
            return {"stall": me, "online": online, "orders": rows, "rejects": rej}

def serve():
    stall = Stall()
    for d in (("9000000001", "1111", "Selvam Tea Stall", "Selvam", "selvam@examplebank"),
              ("9000000002", "2222", "Kumar Tea Stall", "Kumar", "kumar@examplebank")):
        try: stall.register(*d)
        except ValueError: pass
    bank_key = os.getenv("BANK_KEY") or secrets.token_hex(4)
    page = Path(__file__).with_name("index.html")

    class H(BaseHTTPRequestHandler):
        def send(self, code, body, kind="application/json"):
            data = body if isinstance(body, bytes) else json.dumps(body).encode()
            self.send_response(code)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def who(self, name, value):
            return secrets.compare_digest(self.headers.get(name, "").encode(), value.encode())

        def user(self):
            return stall.login(self.headers.get("X-Phone", ""), self.headers.get("X-Pin", ""))

        def do_GET(self):
            if self.path in ("/", "/bank"):
                return self.send(200, page.read_bytes(), "text/html; charset=utf-8")
            if self.path == "/api/state":
                sid = self.user()
                if sid: return self.send(200, stall.state(sid))
            self.send(403, {"error": "not allowed"})

        def do_POST(self):
            try:
                b = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
                if self.path == "/api/register":
                    stall.register(b["phone"], b["pin"], b["name"], b["owner"], b["upi"]); return self.send(200, {})
                if self.path in ("/api/order", "/api/claim"):
                    sid = self.user()
                    if not sid: return self.send(403, {"error": "login failed"})
                    if self.path == "/api/order": return self.send(200, {"ref": stall.new_order(sid, b["item"])})
                    stall.claim(sid, b["ref"]); return self.send(200, {})
                if not self.who("X-Bank-Key", bank_key): return self.send(403, {"error": "wrong bank key"})
                if self.path == "/api/heartbeat":
                    stall.beat = stall.clock(); return self.send(200, {})
                if self.path == "/api/feed":
                    return self.send(200, {"result": stall.bank_entry(b["utr"], b["ref"], b["amount"])})
                self.send(404, {"error": "not found"})
            except (KeyError, ValueError, TypeError):
                self.send(400, {"error": "bad request"})

        def log_message(self, *a): pass

    print(f"PakkaPay: http://localhost:8000   demo logins 9000000001/1111, 9000000002/2222\nBank:  http://localhost:8000/bank   key {bank_key}")
    ThreadingHTTPServer(("0.0.0.0", 8000), H).serve_forever()

if __name__ == "__main__":
    serve()
