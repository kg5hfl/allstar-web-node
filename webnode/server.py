"""AllStar Web Node: the web page and what it talks to. Runs on the AllStar (ASL3) machine.
https only (browsers allow the microphone only there), home network and VPN addresses only."""
import base64, hashlib, hmac, ipaddress, json, os, socket, ssl, struct, sys, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from node import Node

HERE = os.path.dirname(os.path.abspath(__file__))
CONF = os.environ.get("WEBNODE_CONF", "/etc/webnode")
STATE = os.environ.get("STATE_DIRECTORY", "/var/lib/webnode")
with open(os.path.join(CONF, "config.json"), encoding="utf-8") as f:
    config = json.load(f)

PRIVATE = [ipaddress.ip_network(n) for n in (
    "127.0.0.0/8", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16",
    "100.64.0.0/10",                            # Tailscale
    "::1/128", "fc00::/7", "fe80::/10")]
wrong = {}                                      # address -> (wrong passwords, blocked until)
wrong_lock = threading.Lock()


def hash_password(password, salt):
    return hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=2 ** 14, r=8, p=1).hex()


def login(ip, password):
    with wrong_lock:                            # one try at a time
        count, until = wrong.get(ip, (0, 0))
        if time.monotonic() < until:
            return {"ok": False, "message": "Too many wrong passwords. Wait a minute"}
        if hmac.compare_digest(hash_password(str(password or ""), config["salt"]), config["password"]):
            wrong.pop(ip, None)
            print(f"{ip} logged in", flush=True)
            return {"ok": True, "token": config["token"]}
        count += 1
        if len(wrong) > 1000:
            wrong.clear()
        wrong[ip] = (0, time.monotonic() + 60) if count >= 5 else (count, 0)
        print(f"{ip}: wrong password", flush=True)
        time.sleep(0.5)
        return {"ok": False, "message": "Wrong password"}


class WebSocket:
    """Just enough of RFC 6455: whole frames, text and binary."""
    TEXT, BINARY, CLOSE, PING, PONG = 1, 2, 8, 9, 10

    def __init__(self, sock):
        self.sock, self.buf, self.lock = sock, b"", threading.Lock()

    def _read(self, n):
        while len(self.buf) < n:
            got = self.sock.recv(65536)
            if not got:
                raise ConnectionError("closed")
            self.buf += got
        out, self.buf = self.buf[:n], self.buf[n:]
        return out

    def recv(self):
        """(kind, data) of the next text/binary/close frame; answers pings."""
        while True:
            b1, b2 = self._read(2)
            op, n = b1 & 0x0F, b2 & 0x7F
            if n == 126:
                n = struct.unpack(">H", self._read(2))[0]
            elif n == 127:
                n = struct.unpack(">Q", self._read(8))[0]
            if n > 1 << 20:
                raise ConnectionError("frame too big")
            mask = self._read(4) if b2 & 0x80 else None
            data = self._read(n)
            if mask and n:
                m = (mask * (n // 4 + 1))[:n]
                data = (int.from_bytes(data, "big") ^ int.from_bytes(m, "big")).to_bytes(n, "big")
            if op == self.PING:
                self.send(self.PONG, data)
            elif op != self.PONG:
                return (self.BINARY if op == 0 else op), data

    def send(self, op, data=b""):
        n, head = len(data), bytes([0x80 | op])
        if n < 126:
            head += bytes([n])
        elif n < 65536:
            head += bytes([126]) + struct.pack(">H", n)
        else:
            head += bytes([127]) + struct.pack(">Q", n)
        with self.lock:
            self.sock.sendall(head + data)

    def send_json(self, obj):
        self.send(self.TEXT, json.dumps(obj).encode())


class Handler(BaseHTTPRequestHandler):
    server_version, sys_version = "WebNode", ""
    plain = False

    def setup(self):                            # in this request's own thread
        self.request.settimeout(10)
        if self.request.recv(1, socket.MSG_PEEK) == b"\x16":
            self.request = self.server.tls.wrap_socket(self.request, server_side=True)
        else:
            self.plain = True                   # typed http:// : send them to https://
        super().setup()

    def home(self):
        try:
            ip = ipaddress.ip_address(self.client_address[0])
        except ValueError:
            return False
        ip = getattr(ip, "ipv4_mapped", None) or ip
        return any(ip in net for net in PRIVATE)

    def good_token(self, token):
        return hmac.compare_digest(token.encode(errors="replace"), config["token"].encode())

    def allowed(self):
        return self.good_token(self.headers.get("Authorization", "").removeprefix("Bearer "))

    def reply(self, code, data, kind="application/json"):
        body = data if isinstance(data, bytes) else json.dumps(data).encode()
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Frame-Options", "DENY")
        self.end_headers()
        self.wfile.write(body)

    def refuse(self):
        """True = already answered: not a home address, or http instead of https."""
        self.close_connection = True
        if not self.home():
            self.reply(403, {"ok": False, "message": "Only from your home network or VPN"})
        elif self.plain:
            self.send_response(301)
            self.send_header("Location", f"https://{self.headers.get('Host', '')}/")
            self.send_header("Content-Length", "0")
            self.end_headers()
        else:
            return False
        return True

    def do_GET(self):
        if self.refuse():
            return
        if self.path in ("/api/talk", "/api/listen"):
            return self.websocket(node.talk if self.path == "/api/talk" else node.listen)
        if self.path in ("/", "/index.html"):
            with open(os.path.join(HERE, "index.html"), "rb") as f:
                return self.reply(200, f.read(), "text/html; charset=utf-8")
        if not self.allowed():
            return self.reply(401, {"ok": False, "message": "Log in first"})
        if self.path == "/api/status":
            try:
                return self.reply(200, node.status())
            except Exception as e:  # noqa: BLE001  (asterisk missing or hung)
                print("status:", e, file=sys.stderr, flush=True)
                return self.reply(200, {"ok": False, "message": "AllStar (Asterisk) isn't answering"})
        self.reply(404, {"ok": False, "message": "Not found"})

    def do_POST(self):
        if self.refuse():
            return
        try:
            body = json.loads(self.rfile.read(min(int(self.headers.get("Content-Length", 0)), 2000)) or b"{}")
        except ValueError:
            body = None
        body = body if isinstance(body, dict) else {}
        if self.path == "/api/login":
            return self.reply(200, login(self.client_address[0], body.get("password")))
        if not self.allowed():
            return self.reply(401, {"ok": False, "message": "Log in first"})
        do = {"/api/connect": lambda: node.connect(body.get("node")),
              "/api/disconnect": node.disconnect,
              "/api/scan": lambda: node.scan(body.get("nodes")),
              "/api/level": lambda: node.set_level(body.get("level")),
              "/api/buttons": lambda: node.edit_buttons(body.get("action"), body.get("name"), body.get("node")),
              }.get(self.path)
        if not do:
            return self.reply(404, {"ok": False, "message": "Not found"})
        try:
            result = do()
        except Exception as e:  # noqa: BLE001
            print(f"{self.path}:", e, file=sys.stderr, flush=True)
            result = {"ok": False, "message": "AllStar (Asterisk) isn't answering"}
        self.reply(200, result)

    def websocket(self, serve):
        key = self.headers.get("Sec-WebSocket-Key", "")
        if "websocket" not in self.headers.get("Upgrade", "").lower() or not key:
            return self.reply(400, {"ok": False, "message": "?"})
        accept = hashlib.sha1((key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode()).digest()
        self.protocol_version = "HTTP/1.1"      # WebSocket needs 1.1: on 1.0 some browsers hang up right away
        self.send_response(101)
        self.send_header("Upgrade", "websocket")
        self.send_header("Connection", "Upgrade")
        self.send_header("Sec-WebSocket-Accept", base64.b64encode(accept).decode())
        self.end_headers()
        self.wfile.flush()
        self.connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        ws = WebSocket(self.connection)
        try:
            op, token = ws.recv()               # first message: the token from logging in
            if op != ws.TEXT or not self.good_token(token.decode(errors="replace")):
                return ws.send_json({"state": "error", "message": "Log in first"})
            serve(ws)
        except (OSError, ValueError):
            pass

    def log_message(self, *args):
        pass                                    # no line for every status poll


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, request, client_address):
        if not isinstance(sys.exc_info()[1], OSError):      # browsers hang up on a new certificate
            super().handle_error(request, client_address)


if __name__ == "__main__":
    node = Node(config["node"], STATE)
    server = Server(("0.0.0.0", config["port"]), Handler)
    server.tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server.tls.load_cert_chain(os.path.join(CONF, "cert.pem"), os.path.join(CONF, "key.pem"))
    print(f"Node {config['node']}: page ready on https port {config['port']}", flush=True)
    server.serve_forever()
