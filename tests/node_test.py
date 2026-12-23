"""Everything, on a THROWAWAY AllStar machine only: logs in to the real page server, connects, talks,
listens and scans between this node and three pretend nodes on the same machine. Never run it on a
node in use. First: sudo python3 tests/node_test.py prepare   (adds the pretend nodes 1991-1993)
Then:  python3 tests/node_test.py <page password>"""
import base64, http.client, json, os, socket, ssl, struct, subprocess, sys, threading, time
import numpy as np

FAR = {"1991": (32101, 34101), "1992": (32102, 34102), "1993": (32103, 34103)}      # send to, listen on
if sys.argv[1] == "prepare":
    p = "/etc/asterisk/rpt.conf"
    s = open(p).read()
    s = s.replace("[nodes]\n", "[nodes]\n" + "".join(f"{n} = radio@127.0.0.1/{n},NONE\n" for n in FAR), 1)
    s += "".join(f"\n[{n}](node-main)\nrxchannel = USRP/127.0.0.1:{b}:{a}\nduplex = 0\ntelemdefault = 0\nhangtime = 100\nidrecording =\n" for n, (a, b) in FAR.items())
    open(p, "w").write(s)
    sys.exit(subprocess.run(["systemctl", "restart", "asterisk"]).returncode)

bad, tls = [], ssl._create_unverified_context()


def check(name, ok, detail=""):
    print("PASS" if ok else "FAIL", name, "" if ok else detail, flush=True)
    ok or bad.append(name)


def api(path, body=None, token=""):
    c = http.client.HTTPSConnection("127.0.0.1", 8443, context=tls, timeout=60)
    c.request("GET" if body is None else "POST", path, None if body is None else json.dumps(body), {"Authorization": "Bearer " + token})
    r = c.getresponse()
    return r.status, json.loads(r.read())


class Ws:                                       # the browser's side
    def __init__(self, path, token):
        self.s = tls.wrap_socket(socket.create_connection(("127.0.0.1", 8443)))
        self.s.sendall(f"GET {path} HTTP/1.1\r\nHost: x\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Key: {base64.b64encode(os.urandom(16)).decode()}\r\nSec-WebSocket-Version: 13\r\n\r\n".encode())
        self.f = self.s.makefile("rb")
        while self.f.readline().strip():
            pass
        self.send(1, token.encode())

    def send(self, op, data):
        m = os.urandom(4)
        n = len(data)
        head = bytes([0x80 | op]) + (bytes([0x80 | n]) if n < 126 else bytes([0xFE]) + struct.pack(">H", n))
        self.s.sendall(head + m + bytes(b ^ m[i % 4] for i, b in enumerate(data)))

    def recv(self):
        a, n = self.f.read(2)
        n = struct.unpack(">H", self.f.read(2))[0] if n == 126 else n
        d = self.f.read(n)
        return (a & 15, json.loads(d) if a & 15 == 1 else d)


class Far:                                      # a pretend station
    def __init__(self, to, listen):
        self.to, self.got, self.key = to, [], 0
        self.s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.s.bind(("127.0.0.1", listen))
        threading.Thread(target=self.rx, daemon=True).start()

    def rx(self):
        while True:
            d = self.s.recv(2000)
            self.key = struct.unpack("!I", d[12:16])[0]
            if len(d) == 352 and self.key:
                self.got.append(np.frombuffer(d[32:], "<i2").astype(float))

    def say(self, hz, secs):
        t0 = time.monotonic()
        for f in range(int(secs * 50)):
            pcm = (8000 * np.sin(2 * np.pi * hz * (np.arange(160) + f * 160) / 8000)).astype("<i2").tobytes()
            self.s.sendto(struct.pack("!4s7I", b"USRP", f, 0, 1, 0, 0, 0, 0) + pcm, ("127.0.0.1", self.to))
            time.sleep(max(0, t0 + (f + 1) * 0.02 - time.monotonic()))
        self.s.sendto(struct.pack("!4s7I", b"USRP", 0, 0, 0, 0, 0, 0, 0), ("127.0.0.1", self.to))


def heard(pieces):                              # seconds, main tone, how loud
    x = np.concatenate(pieces) if pieces else np.zeros(8)
    return round(len(x) / 8000, 2), round(float(np.argmax(np.abs(np.fft.rfft(x))) * 8000 / len(x))), round(float(np.percentile(np.abs(x), 95)) / 32768, 2)


# ---- who may come in
c = socket.create_connection(("127.0.0.1", 8443)); c.sendall(b"GET / HTTP/1.1\r\nHost: box:8443\r\n\r\n")
check("http:// is sent on to https://", b"Location: https://box:8443/" in c.recv(1000))
check("nothing without logging in", api("/api/status")[0] == 401 and api("/api/connect", {"node": "1991"})[0] == 401)
w = Ws("/api/talk", "wrong"); check("Talk refused without logging in", w.recv()[1]["state"] == "error")
check("wrong password refused", not api("/api/login", {"password": "nope"})[1]["ok"])
r = api("/api/login", {"password": sys.argv[1]})[1]; token = r.get("token", ""); check("right password works", r["ok"], r)
A = lambda path, body=None: api(path, body, token)[1]
st = lambda: A("/api/status")
modes = lambda: {x["node"]: x["mode"] for x in st()["links"]}
far = {n: Far(*p) for n, p in FAR.items()}
s = st(); check("node running, nothing connected", s["ok"] and s["links"] == [], s)
check("bad node numbers refused", not any(A("/api/connect", {"node": n})["ok"] for n in ("", "12", "1991; ls", None, s["node"])))
w = Ws("/api/talk", token); check("not connected: Talk refused", w.recv()[1]["state"] == "error")
check("buttons", A("/api/buttons", {"action": "add", "name": "One", "node": "1991"})["ok"] and st()["buttons"] == [{"name": "One", "node": "1991"}])

# ---- talk and listen
r = A("/api/connect", {"node": "1991"}); check("connects", r["ok"] and modes() == {"1991": "T"}, (r, modes()))
t = np.arange(16000 * 4) / 16000
pcm = (32767 * 0.05 * np.sin(2 * np.pi * 800 * t) * (np.sin(2 * np.pi * 1.5 * t) > -0.6)).astype("<i2").tobytes()


def talk(secs, end=True):
    w = Ws("/api/talk", token); first = w.recv()[1]; t0 = time.monotonic()
    for i in range(0, int(secs * 32000), 640):
        w.send(2, pcm[i:i + 640]); time.sleep(max(0, t0 + i / 32000 - time.monotonic()))
    if end:
        w.send(1, b"end")
    return first, w


far["1991"].got.clear(); first, w = talk(3.5, False)
check("keyed, and the page shows it", first["state"] == "on" and st()["transmitting"])
w2 = Ws("/api/talk", token); check("a second talker is refused", "already" in w2.recv()[1]["message"])
r = w.recv()[1]; time.sleep(0.6)
check("lost connection: unkeys by itself", r == {"state": "off", "message": "connection lost"} and not far["1991"].key and not st()["transmitting"], r)
h = heard(far["1991"].got); check("the other station heard you", 2.8 < h[0] < 4.5 and abs(h[1] - 800) < 6 and 0.2 < h[2] < 0.4, h)
print("     ", h)
A("/api/level", {"level": 20}); far["1991"].got.clear(); first, w = talk(2); r = w.recv()[1]; time.sleep(0.6)
h2 = heard(far["1991"].got); check("let go: unkeys. Level 20 is half as loud", r["message"] == "released" and not far["1991"].key and 0.42 < h2[2] / h[2] < 0.54, (r, h2))
A("/api/level", {"level": 42})
ear, sound = Ws("/api/listen", token), []


def hear():
    while True:
        op, d = ear.recv()
        if op == 2:
            sound.append(np.frombuffer(d, "<i2").astype(float))


threading.Thread(target=hear, daemon=True).start(); time.sleep(0.5)
far["1991"].say(1000, 2); time.sleep(0.5); h = heard(sound)
check("you hear the other station", 1.8 < h[0] < 2.3 and abs(h[1] - 1000) < 5, h)

# ---- scan
r = A("/api/scan", {"nodes": ["1991", "1992", "1993"]}); check("scan: all listen only", r["ok"] and modes() == dict.fromkeys(FAR, "R"), (r, modes()))
w = Ws("/api/talk", token); check("Talk refused while scanning", "listen only" in w.recv()[1]["message"])
for f in far.values(): f.got.clear()
sound.clear(); far["1992"].say(700, 2); time.sleep(0.6); h = heard(sound); s = st()
check("you hear 1992, no other node does", 1.8 < h[0] < 2.3 and abs(h[1] - 700) < 5 and not any(f.got for f in far.values()), (h, [len(f.got) for f in far.values()]))
check("the page shows who talked", s["heard"].get("1992", 99) < 3 and "1991" not in s["heard"], s["heard"])
r = A("/api/connect", {"node": "1993"}); check("Talk here: only that node is left", r["ok"] and modes() == {"1993": "T"} and not st()["scanning"], (r, modes()))
r = A("/api/connect", {"node": "1994"}); check("a node that doesn't exist: says so, nothing left connected", not r["ok"] and modes() == {}, (r, modes()))
fine = 0
for _ in range(5):                              # AllStar loses commands now and then: it must notice and repeat them
    a = A("/api/scan", {"nodes": list(FAR)}); up = modes(); b = A("/api/connect", {"node": "1992"})
    fine += a == {"ok": True, "message": ""} and up == dict.fromkeys(FAR, "R") and b["ok"] and modes() == {"1992": "T"}
check("scan and Talk here, 5 times over", fine == 5, fine)
r = A("/api/disconnect", {}); check("disconnected", r["ok"] and st()["links"] == [])
A("/api/buttons", {"action": "delete", "name": "", "node": "1991"})
for _ in range(5): r = api("/api/login", {"password": "nope"})[1]
check("5 wrong passwords: that address waits a minute", "Wait" in api("/api/login", {"password": sys.argv[1]})[1]["message"])
print("RESULT:", "FAIL " + str(bad) if bad else "PASS")
