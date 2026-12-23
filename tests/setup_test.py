"""The settings changes, tried on copies of ASL3's own files (nothing on the machine is touched):
    python3 tests/setup_test.py <folder with rpt.conf, modules.conf and rpt_http_registrations.conf>"""
import os, re, sys
sys.dont_write_bytecode = True
os.environ["WEBNODE_ASTERISK"] = sys.argv[1]
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "webnode"))
import setup_node as s
bad = []


def check(name, ok, detail=""):
    print("PASS" if ok else "FAIL", name, "" if ok else detail)
    ok or bad.append(name)


def active(text):
    return [x.split(";")[0].strip() for x in text.splitlines() if x.split(";")[0].strip()]


rpt, mod, reg = (s.undo(s.read(n)) for n in ("rpt.conf", "modules.conf", s.REG))
new = s.new_rpt(rpt, "654321")
check("node added", s.sections(new)["654321"][2] == "USRP/127.0.0.1:34001:32001" and "654321 = radio@127.0.0.1/654321,NONE" in active(new))
check("the sample node 1999 is parked", "1999" not in s.sections(new) and not any(x.startswith("1999 =") for x in active(new)))
check("undo gives the same file back", s.undo(new) == rpt)
check("twice is the same as once", s.new_rpt(new, "654321") == new)
radio = rpt.replace("[1999](node-main)\nrxchannel = SimpleUSB/1999 ", "[61234](node-main)\nrxchannel = SimpleUSB/61234 ") \
           .replace("1999 = radio@127.0.0.1/1999", "61234 = radio@127.0.0.1/61234")
n = s.new_rpt(radio, "654321")
check("a real radio node next to it stays", s.sections(n)["61234"][2] == "SimpleUSB/61234" and s.undo(n) == radio)
n = s.new_rpt(radio, "61234")
check("the same node: its radio is parked", s.sections(n)["61234"][2].startswith("USRP") and len(re.findall(r"(?m)^\[61234\]", n)) == 1
      and active(n).count("61234 = radio@127.0.0.1/61234,NONE") == 1 and s.undo(n) == radio)
m = s.new_modules(mod, False)
check("modules: usrp on, simpleusb off", "load = chan_usrp.so" in active(m) and "noload = chan_simpleusb.so" in active(m) and s.undo(m) == mod)
m = s.new_modules(mod, True)
check("modules: simpleusb stays when a radio uses it", any(re.match(r"load\s*= chan_simpleusb.so", x) for x in active(m)) and s.undo(m) == mod)
r = s.new_registration(reg, "654321", r"p\1w$x")
check("registration", [x for x in active(r) if x.startswith("register =>")] == [r"register => 654321:p\1w$x@register.allstarlink.org"]
      and s.undo(r) == reg, active(r))
print("RESULT:", "FAIL " + str(bad) if bad else "PASS")
sys.exit(bool(bad))
