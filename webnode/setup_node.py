"""Used by install.sh and the webnode command: changes the AllStar (ASL3) settings, and puts them back.

Every line it changes is kept, commented out with ";webnode-was:", and every line it adds sits between
two ";webnode" marker lines. "restore" takes out only those, so your own later changes stay.
"""
import hashlib, json, os, re, secrets, shutil, sys, time, urllib.request

AST = os.environ.get("WEBNODE_ASTERISK", "/etc/asterisk")
CONF = os.environ.get("WEBNODE_CONF", "/etc/webnode")
REGISTER = os.environ.get("WEBNODE_REGISTER", "https://register.allstarlink.org/")
REG = "rpt_http_registrations.conf"
WAS, START, END = ";webnode-was:", ";webnode-start (added by AllStar Web Node)", ";webnode-end"
STANZA = """[{n}](node-main)
; No radio: the sound goes to the web page program. USRP/<send to>:<port>:<listen port>
rxchannel = USRP/127.0.0.1:34001:32001
duplex = 0                      ; no courtesy tones or hang time of its own
telemdefault = 0
hangtime = 100
idrecording =
"""


def read(name):
    with open(os.path.join(AST, name), encoding="utf-8", errors="surrogateescape", newline="") as f:
        return f.read()


def write(name, text):                          # keeps the file's owner and permissions
    with open(os.path.join(AST, name), "r+", encoding="utf-8", errors="surrogateescape", newline="") as f:
        f.write(text)
        f.truncate()


def undo(text):
    out, ours = [], False
    for line in text.splitlines(keepends=True):
        if line.startswith(START):
            ours = True
        elif line.startswith(END):
            ours = False
        elif not ours:
            out.append(line[len(WAS):] if line.startswith(WAS) else line)
    return "".join(out)


def block(text):
    return f"{START}\n{text.rstrip()}\n{END}\n"


def sections(text):
    """{node: (start, end, its rxchannel)} of every node section in rpt.conf"""
    heads = list(re.finditer(r"(?m)^\[([^\]]+)\].*\n?", text))
    out = {}
    for i, h in enumerate(heads):
        if h[1].isdigit():
            end = heads[i + 1].start() if i + 1 < len(heads) else len(text)
            rx = re.search(r"(?m)^\s*rxchannel\s*=\s*([^;\s]+)", text[h.start():end])
            out[h[1]] = (h.start(), end, rx[1] if rx else "")
    return out


def comment_out(text, start, end):
    lines = text[start:end].splitlines(keepends=True)
    while lines and (not lines[-1].strip() or lines[-1].lstrip().startswith(";")):
        end -= len(lines.pop())                 # comments after it belong to what comes next
    return text[:start] + "".join(WAS + x for x in lines) + text[end:]


def new_rpt(text, node):
    """rpt.conf with a radioless `node`. The untouched sample node 1999 that ASL3 comes with is parked."""
    text = undo(text)
    for n in dict.fromkeys((node, "1999")):
        s = sections(text)
        if n in s and (n == node or s[n][2] == "SimpleUSB/1999"):
            text = comment_out(text, s[n][0], s[n][1])
            if n != node:
                text = re.sub(rf"(?m)^(?=[ \t]*{n}[ \t]*=[ \t]*radio@)", WAS, text)
    if not re.search(rf"(?m)^[ \t]*{node}[ \t]*=[ \t]*radio@", text):
        line = block(f"{node} = radio@127.0.0.1/{node},NONE")
        text, done = re.subn(r"(?m)^(\[nodes\].*\n)", lambda m: m[1] + line, text, count=1)
        if not done:
            raise SystemExit("rpt.conf has no [nodes] section: this doesn't look like ASL3")
    return text + ("" if text.endswith("\n") else "\n") + block(STANZA.format(n=node))


def new_modules(text, simpleusb_used):
    def swap(text, module, want):
        found = re.search(rf"(?m)^[ \t]*(load|noload|require|preload)[ \t]*=>?[ \t]*{re.escape(module)}.*\n?", text)
        if found and (found[1] == "noload") == (want == "noload"):
            return text
        line = block(f"{want} = {module}")
        if found:
            return text[:found.start()] + WAS + found[0].rstrip("\n") + "\n" + line + text[found.end():]
        return re.sub(r"(?m)^(\[modules\].*\n)", lambda m: m[1] + line, text, count=1)

    text = swap(undo(text), "chan_usrp.so", "load")
    return text if simpleusb_used else swap(text, "chan_simpleusb.so", "noload")


def new_registration(text, node, password):
    text = undo(text)
    text = re.sub(rf"(?m)^(?=[ \t]*register[ \t]*=>?[ \t]*({node}|1234):)", WAS, text)     # 1234 = ASL3's sample
    line = block(f"register => {node}:{password}@register.allstarlink.org")
    text, done = re.subn(r"(?mi)^(\[registrations\].*\n)", lambda m: m[1] + line, text, count=1)
    return text if done else text + ("" if text.endswith("\n") else "\n") + block("[registrations]\n" + line.splitlines()[1])


# ---------------------------------------------------------------- what install.sh and webnode ask for
def state(node):
    """new, or radio <its channel>: is this node already set up here some other way?"""
    s = sections(undo(read("rpt.conf")))
    if node not in s or s[node][2] in ("SimpleUSB/1999", "USRP/127.0.0.1:34001:32001"):
        return "new"
    return f"radio {s[node][2] or '?'}"


def registered_already(node):
    for name in (REG, "iax.conf"):
        try:
            if re.search(rf"(?m)^[ \t]*register[ \t]*=>?[ \t]*{node}:", read(name)):
                return True
        except OSError:
            pass
    return False


def check(node, password):
    """Asks AllStarLink about this node password: ok, wrong <what it said>, or unknown <why>"""
    data = {"port": 4569, "data": {"nodes": {node: {"node": node, "passwd": password, "remote": 0}}}}
    try:
        r = urllib.request.Request(REGISTER, json.dumps(data).encode(), {"Content-Type": "application/json"})
        said = "; ".join(map(str, json.load(urllib.request.urlopen(r, timeout=15)).get("data", [])))
    except (OSError, ValueError, AttributeError, TypeError) as e:
        return f"unknown {e}"
    good = re.search(r"successful|\bregistered\b", said) and not re.search(r"(?i)not registered|unsuccessful", said)
    return "ok" if good else f"wrong {said}"


def apply(node, password):
    names = ["rpt.conf", "modules.conf"]
    if password:
        names.append(REG)
        if not os.path.exists(os.path.join(AST, REG)):
            with open(os.path.join(AST, REG), "w") as f:
                f.write("[general]\nregister_interval = 180\n\n[registrations]\n")
    rpt = new_rpt(read("rpt.conf"), node)
    used = any(rx.lower().startswith("simpleusb/") for _, _, rx in sections(rpt).values())
    new = {"rpt.conf": rpt, "modules.conf": new_modules(read("modules.conf"), used)}
    if password:
        new[REG] = new_registration(read(REG), node, password)
    keep = os.path.join(CONF, "backup", time.strftime("%Y-%m-%d_%H%M%S"))
    os.makedirs(keep, mode=0o700, exist_ok=True)
    os.chmod(os.path.join(CONF, "backup"), 0o700)
    for n in names:
        shutil.copy2(os.path.join(AST, n), keep)
    if password:
        shutil.chown(os.path.join(AST, REG), "root", "asterisk")
        os.chmod(os.path.join(AST, REG), 0o640)     # the node password is in it
    for n, text in new.items():
        write(n, text)
    print("A copy of your settings from before is in", keep)


def restore():
    for n in ("rpt.conf", "modules.conf", REG):
        try:
            text = read(n)
        except OSError:
            continue
        if undo(text) != text:
            write(n, undo(text))
            print("Put back", n)


def page(node, password, port):
    salt = secrets.token_hex(16)
    config = {"node": node, "port": int(port), "salt": salt,
              "token": secrets.token_urlsafe(32),   # what a logged-in browser keeps; a new one logs everyone out
              "password": hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=2 ** 14, r=8, p=1).hex()}
    path = os.path.join(CONF, "config.json")
    with open(os.open(path + ".new", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o640), "w") as f:
        json.dump(config, f, indent=1)
    shutil.chown(path + ".new", "root", "asterisk")
    os.chmod(path + ".new", 0o640)
    os.replace(path + ".new", path)


def get(what):
    with open(os.path.join(CONF, "config.json"), encoding="utf-8") as f:
        return json.load(f)[what]


def secret():                                   # passwords come on standard input, never on the command line
    return sys.stdin.readline().rstrip("\n")


if __name__ == "__main__":
    what, args = sys.argv[1], sys.argv[2:]
    if what == "state":
        print(state(args[0]))
    elif what == "registered":
        sys.exit(0 if registered_already(args[0]) else 1)
    elif what == "check":
        print(check(args[0], secret()))
    elif what == "apply":
        apply(args[0], secret())
    elif what == "restore":
        restore()
    elif what == "page":
        page(args[0], secret(), args[1])
    elif what == "get":
        print(get(args[0]))
    else:
        sys.exit("?")
