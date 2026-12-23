"""The AllStar side: audio to and from the node (USRP channel), and its links.

Talking uses a normal ("transceive") link to ONE node. Scanning uses monitor-only links to several.
Monitor-only links don't pass audio to each other, but a normal link next to them would hear them
all, so the two kinds are never up together, and connecting to a node drops every other one first:
two at once would join those two nodes together.
"""
import collections, json, os, queue, re, socket, struct, subprocess, sys, threading, time

import numpy as np

from voice import CatchUp, Decimator, TalkProcessor, from_pcm16, to_pcm16, voice_shaper

TALK_RATE, NODE_RATE = 16000, 8000      # from the page / to and from the node, 16-bit mono
GAP_S = 1.5             # no sound from the page for this long (connection lost) = unkey
MAX_S = 120             # longest single transmission
FRAME = 320             # bytes in 20 ms of node audio
MAX_SCAN = 10
MAX_BUTTONS = 20
SEND_TO, LISTEN_ON = 32001, 34001       # UDP ports, both on this machine only (see setup_node.py)


def cli(command):
    r = subprocess.run(["asterisk", "-rx", command], capture_output=True, text=True, timeout=10)
    return r.stdout


def good_node(node):
    return bool(re.fullmatch(r"[0-9]{4,7}", node))


class Usrp:
    """The node's audio: 32-byte header (its 3rd number = keyed) + 160 samples every 20 ms."""

    def __init__(self):
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.bind(("127.0.0.1", LISTEN_ON))
        self.seq, self.last_rx, self.listeners = 0, 0.0, []
        self.lock = threading.Lock()
        self.unkey()                            # never start keyed (after a crash)
        threading.Thread(target=self.receive, daemon=True).start()

    def send(self, pcm, keyed):
        head = struct.pack("!4s7I", b"USRP", self.seq, 0, keyed, 0, 0, 0, 0)
        self.seq = (self.seq + 1) & 0xFFFFFFFF
        try:
            self.sock.sendto(head + pcm, ("127.0.0.1", SEND_TO))
        except OSError:
            pass                                # Asterisk restarting

    def unkey(self):
        for _ in range(3):                      # UDP: make sure it gets there
            self.send(b"", 0)

    def receive(self):
        while True:
            try:
                data = self.sock.recv(2000)
            except OSError:
                continue                        # Asterisk restarting
            if len(data) != 32 + FRAME or data[:4] != b"USRP" or not struct.unpack("!I", data[12:16])[0]:
                continue
            self.last_rx = time.monotonic()
            with self.lock:
                for q in self.listeners:
                    try:
                        q.put_nowait(data[32:])
                    except queue.Full:
                        pass


class Node:
    def __init__(self, number, state_dir):
        self.number = number
        self.file = os.path.join(state_dir, "settings.json")
        self.saved = {"buttons": [], "level": 42}
        try:
            with open(self.file, encoding="utf-8") as f:
                self.saved.update(json.load(f))
        except (OSError, ValueError):
            pass
        self.usrp = Usrp()
        self.talking, self.changing, self.saving = threading.Lock(), threading.Lock(), threading.Lock()
        self.scanning, self.heard = threading.Event(), {}
        self.cached = (0.0, None)
        self.loud = -26.0                       # how loud the last talker was: the next Talk starts there
        self.activity = collections.deque(maxlen=30)
        try:
            if any(x["mode"] in "RL" for x in self.links()):
                self.scanning.set()             # restarted during a scan
        except (OSError, subprocess.SubprocessError):
            pass
        threading.Thread(target=self.watch, daemon=True).start()

    def log(self, text):
        print(text, flush=True)
        self.activity.appendleft([int(time.time()), text])

    # ------------------------------------------------------------ settings kept for every browser
    def save(self):
        with open(self.file + ".new", "w", encoding="utf-8") as f:
            json.dump(self.saved, f)
        os.replace(self.file + ".new", self.file)

    def label(self, node):
        name = {n: name for name, n in self.saved["buttons"]}.get(node)
        return f"{name} ({node})" if name else node

    def set_level(self, level):
        if not isinstance(level, (int, float)) or not 5 <= level <= 100:
            return {"ok": False, "message": "The level goes from 5 to 100"}
        with self.saving:
            self.saved["level"] = int(level)
            self.save()
        return {"ok": True, "message": f"Transmit level {int(level)}"}

    def edit_buttons(self, action, name, node):
        """add (a node that has a button already gets the new name) or delete."""
        name, node = " ".join(str(name or "").split()), str(node or "").strip()
        if not good_node(node):
            return {"ok": False, "message": "Type a node number (4 to 7 digits)"}
        with self.saving:
            now = self.saved["buttons"]
            if action == "delete":
                new, said = [b for b in now if b[1] != node], "Button deleted"
            elif action != "add":
                return {"ok": False, "message": "?"}
            elif not 1 <= len(name) <= 16 or not name.isprintable():
                return {"ok": False, "message": "Type a name, up to 16 letters"}
            elif any(b[0].lower() == name.lower() and b[1] != node for b in now):
                return {"ok": False, "message": f"There is already a button called {name}"}
            elif any(b[1] == node for b in now):
                new, said = [[name, node] if b[1] == node else b for b in now], f"Renamed to {name}"
            elif len(now) >= MAX_BUTTONS:
                return {"ok": False, "message": f"{MAX_BUTTONS} buttons is the most it holds"}
            else:
                new, said = now + [[name, node]], f"Button {name} added"
            self.saved["buttons"] = new
            try:
                self.save()
            except OSError:
                self.saved["buttons"] = now
                return {"ok": False, "message": "Couldn't save the buttons"}
        return {"ok": True, "message": said}

    # ------------------------------------------------------------ links
    def links(self):
        """Every link: state, mode (T = talk, R or L = monitor only, C = connecting), keyed."""
        out, found = cli(f"rpt xnode {self.number}"), []
        m = re.search(r"^RPT_ALINKS=(.*)$", out, re.M)
        flags = {n: (mode, k == "K") for n, mode, k in re.findall(r"(\d+)([A-Z])([KU])", m[1])} if m else {}
        for line in out.splitlines():
            m = re.match(r"^(\d+)\s.*\s([A-Z]{4,})\s*$", line)
            if m:
                mode, keyed = flags.get(m[1], ("C", False))
                found.append({"node": m[1], "state": m[2], "mode": mode, "keyed": keyed})
        return found

    def talk_links(self):
        return [x["node"] for x in self.links() if x["state"] == "ESTABLISHED" and x["mode"] == "T"]

    def status(self):
        if time.monotonic() - self.cached[0] > (0.4 if self.scanning.is_set() else 0.8):
            local = cli("rpt localnodes")
            reg = re.search(rf"\s{self.number}\s.*(?<!Not) Registered\s*$", cli("rpt show registrations"), re.M)
            self.cached = (time.monotonic(), {"running": bool(re.search(rf"\b{self.number}\b", local)),
                                              "registered": bool(reg), "links": self.links()})
        now, names = time.monotonic(), {n: name for name, n in self.saved["buttons"]}
        facts = self.cached[1]
        return {"ok": facts["running"], **facts, "node": self.number, "private": int(self.number) < 2000,
                "message": "" if facts["running"] else "AllStar (Asterisk) isn't running on the node machine",
                "links": [{**x, "name": names.get(x["node"], x["node"])} for x in facts["links"]],
                "receiving": now - self.usrp.last_rx < 0.3, "transmitting": self.talking.locked(),
                "scanning": self.scanning.is_set(), "level": self.saved["level"],
                "heard": {n: round(now - t, 1) for n, t in list(self.heard.items())},
                "buttons": [{"name": name, "node": n} for name, n in self.saved["buttons"]],
                "activity": list(self.activity)}

    def order(self, what, nodes):
        """what: 1 = drop, 2 = link monitor-only, 3 = link to talk. AllStar silently loses a command
        that comes right behind another, so leave a gap; the callers check, and send lost ones again."""
        for n in nodes:
            cli(f"rpt cmd {self.number} ilink {what} {n}")
            time.sleep(0.1)

    def drop(self, nodes):
        """Drops these links and makes sure they are gone. False = still there after 5 s."""
        if not nodes:
            return True
        self.order(1, nodes)
        for i in range(1, 11):
            left = {x["node"] for x in self.links()} & set(nodes)
            if not left:
                return True
            if i % 3 == 0:
                self.order(1, left)
            time.sleep(0.5)
        return False

    def connect(self, node):
        node = str(node or "").strip()
        if not good_node(node):
            return {"ok": False, "message": "Type a node number (4 to 7 digits)"}
        if node == self.number:
            return {"ok": False, "message": "That's your own node"}
        with self.changing:
            if self.talking.locked():
                return {"ok": False, "message": "Stop talking first"}
            r = self.connect_only(node)
            self.cached = (0.0, None)           # show the change at once
        self.log(f"Connected to {self.label(node)}" if r["ok"] else f"Couldn't connect to {self.label(node)}")
        return r

    def connect_only(self, node):
        self.scanning.clear()
        # a monitor-only link to this same node goes too: a fresh link is quicker than changing it
        if not self.drop([x["node"] for x in self.links() if x["node"] != node or x["mode"] != "T"]):
            return {"ok": False, "message": "The other nodes didn't disconnect, so I didn't connect. Try again"}
        if not any(x["node"] == node and x["mode"] == "T" for x in self.links()):
            self.order(3, [node])
        for i in range(1, 17):                  # up to 8 s for the other end to answer
            time.sleep(0.5)
            if node in self.talk_links():
                return {"ok": True, "message": f"Connected to {self.label(node)}"}
            if i % 4 == 0 and not any(x["node"] == node for x in self.links()):
                self.order(3, [node])
        self.drop([node])
        return {"ok": False, "message": f"{self.label(node)} didn't answer"}

    def scan(self, nodes):
        nodes = list(dict.fromkeys(str(n).strip() for n in nodes)) if isinstance(nodes, list) else []
        if not nodes or len(nodes) > MAX_SCAN or self.number in nodes or not all(map(good_node, nodes)):
            return {"ok": False, "message": f"Pick 1 to {MAX_SCAN} nodes to scan"}
        with self.changing:
            if self.talking.locked():
                return {"ok": False, "message": "Stop talking first"}
            self.cached = (0.0, None)
            self.scanning.clear()
            now = self.links()
            keep = [x["node"] for x in now if x["mode"] == "R" and x["node"] in nodes]
            if not self.drop([x["node"] for x in now if x["node"] not in keep]):
                return {"ok": False, "message": "The other nodes didn't disconnect, so I didn't scan. Try again"}
            self.heard.clear()
            self.order(2, [n for n in nodes if n not in keep])
            up = set()
            for i in range(1, 17):
                time.sleep(0.5)
                now = self.links()
                up = {x["node"] for x in now if x["state"] == "ESTABLISHED" and x["mode"] == "R"}
                if up >= set(nodes):
                    break
                if i % 4 == 0:
                    self.order(2, set(nodes) - {x["node"] for x in now})
            self.drop([n for n in nodes if n not in up])
            self.cached = (0.0, None)
            if not up:
                return {"ok": False, "message": "None of them answered"}
            self.scanning.set()
        missing = [self.label(n) for n in nodes if n not in up]
        self.log("Scanning " + ", ".join(self.label(n) for n in nodes if n in up))
        return {"ok": True, "message": "No answer from " + ", ".join(missing) if missing else ""}

    def disconnect(self):
        with self.changing:
            self.scanning.clear()
            had = self.links()
            done = self.drop([x["node"] for x in had])
            self.cached = (0.0, None)
        if done and had:
            self.log("Disconnected")
        return {"ok": done, "message": "Disconnected" if done else "A node didn't disconnect. Try again"}

    def watch(self):
        """While scanning: who is talking, and no talk link next to the monitor-only ones (someone
        connecting in to us would hear every node we scan)."""
        while True:
            time.sleep(0.4)
            if not self.scanning.is_set():
                continue
            try:
                with self.changing:
                    if not self.scanning.is_set():
                        continue
                    now = self.links()
                    if any(x["mode"] == "T" for x in now):
                        self.drop([x["node"] for x in now if x["mode"] in "RL"])
                        self.scanning.clear()
                        self.log("Scan ended: another node connected to yours")
                    elif not now:
                        self.scanning.clear()
                    for x in now:
                        if x["keyed"]:
                            self.heard[x["node"]] = time.monotonic()
            except (OSError, subprocess.SubprocessError) as e:
                print("scan:", e, file=sys.stderr, flush=True)

    # ------------------------------------------------------------ audio
    def send_paced(self, line, lock, state):
        """Your voice to the node, 20 ms at a time, in real time."""
        shape, process = voice_shaper(TALK_RATE), TalkProcessor(self.loud)
        down, level, rest = Decimator(TALK_RATE, NODE_RATE), self.saved["level"] / 100, b""
        due = time.monotonic()
        while not state["dead"]:
            with lock:
                block = line.next()
            if block is None:
                if state["released"]:
                    break
                time.sleep(0.004)
                due = max(due, time.monotonic())
                continue
            time.sleep(max(0, due - time.monotonic()))
            due += line.N / TALK_RATE
            rest += to_pcm16(down(process(shape(block))) * level)
            while len(rest) >= FRAME and not state["dead"]:
                self.usrp.send(rest[:FRAME], 1)
                rest = rest[FRAME:]
                state["sent"] += 0.02
        self.loud = process.loud

    def talk(self, ws):
        with self.changing:                     # never while links are being changed
            if self.scanning.is_set():
                return ws.send_json({"state": "error", "message": "Scanning is listen only: pick a node to talk on"})
            to = self.talk_links()
            if not to:
                return ws.send_json({"state": "error", "message": "Connect to a node first"})
            if not self.talking.acquire(blocking=False):
                return ws.send_json({"state": "error", "message": "Someone is already talking"})
        why, sender, state = "connection lost", None, {"released": False, "dead": False, "sent": 0.0}
        try:
            ws.send_json({"state": "on"})
            ws.sock.settimeout(GAP_S)
            line, lock, rest, t0 = CatchUp(), threading.Lock(), b"", time.monotonic()
            sender = threading.Thread(target=self.send_paced, args=(line, lock, state), daemon=True)
            sender.start()
            while True:
                if time.monotonic() - t0 > MAX_S:
                    why = f"time limit ({MAX_S} s)"
                    break
                op, data = ws.recv()
                if op == ws.BINARY:
                    data = rest + data
                    cut = len(data) // 2 * 2
                    rest = data[cut:]
                    with lock:
                        line.add(from_pcm16(data[:cut]))
                elif op == ws.CLOSE or data == b"end":
                    why = "released"
                    break
        except OSError:
            pass
        finally:
            state["released"] = True
            state["dead"] = why != "released"   # lost: unkey now, don't play the rest out
            if sender:
                sender.join(10)
                state["dead"] = True
            self.usrp.unkey()
            self.talking.release()
        self.log(f"You talked to {', '.join(map(self.label, to))}, {state['sent']:.0f} s"
                 + ("" if why == "released" else f" ({why})"))
        try:
            ws.sock.settimeout(5)
            ws.send_json({"state": "off", "message": why})
        except OSError:
            pass

    def listen(self, ws):
        q = queue.Queue(maxsize=100)
        with self.usrp.lock:
            self.usrp.listeners.append(q)
        try:
            ws.sock.settimeout(10)
            ws.send_json({"state": "listening"})
            while True:
                try:
                    ws.send(ws.BINARY, q.get(timeout=5))
                except queue.Empty:
                    ws.send(ws.PING)            # quiet: is the page still there?
        except OSError:
            pass
        finally:
            with self.usrp.lock:
                self.usrp.listeners.remove(q)
