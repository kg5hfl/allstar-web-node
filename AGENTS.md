# AllStar Web Node: handoff for AI assistants

Read this first if you are an AI helping someone install, fix or change this project. People: see
[README.md](README.md), which also says how to give this file to your AI.

## What it is

A web page for talking and listening on AllStarLink (linked ham radio repeaters) with no radio. It runs on
the same machine as the AllStar node (ASL3: Asterisk with app_rpt), on Debian 12 or 13, amd64 or arm64.

```
browser <-- https + WebSockets, port 8443 --> webnode/server.py + node.py <-- USRP (UDP, 127.0.0.1) --> Asterisk <--> AllStarLink
```

The person you're helping is most likely a licensed ham and may not be a programmer. Give exact commands,
one step at a time, and say what they should see.

## Safety rules

1. **Talking here transmits on real repeaters**, under the person's license. Never key up, run a test that
   sends audio, connect to a node or start a scan on a real node unless the person tells you to.
2. **Passwords stay with the person.** Don't ask them to paste the node password or the page password into a
   chat. The installer and `sudo webnode password` ask for them in the terminal.
3. **Don't print these files**, and leave passwords out of logs and bug reports:
   `/etc/asterisk/rpt_http_registrations.conf` (node password), `/etc/webnode/config.json` (login token),
   `/etc/webnode/key.pem` (private key) and `/etc/webnode/backup/` (may hold the node password).
4. **Never open port 8443 to the internet.** Away from home, use a VPN.
5. **Restarting Asterisk drops every link** and stops any radio node on the same machine. Ask first.
6. The program doesn't identify. The person says their own call sign.

## Helping someone install or fix it

Start with this. It changes nothing and says what's wrong:

```
sudo webnode
```

Then, as needed (these only read):

```
sudo journalctl -u webnode -n 50 --no-pager
sudo journalctl -u asterisk -n 50 --no-pager
sudo asterisk -rx "rpt localnodes"
sudo asterisk -rx "rpt show registrations"
sudo asterisk -rx "rpt lstats NODE"
```

The README has the install steps and a table of common problems. The install line is the same for everyone:
`kg5hfl` in it is the GitHub account the program downloads from, not a setting to change.

| On the machine | What it is |
|---|---|
| `/opt/webnode/` | The program. An update overwrites it |
| `/etc/webnode/config.json` | Node number, port, hashed page password, login token |
| `/var/lib/webnode/settings.json` | Saved buttons and transmit level |
| `/etc/asterisk/rpt.conf`, `modules.conf`, `rpt_http_registrations.conf` | AllStar's own settings, which the installer edits |
| `webnode.service` | The service. Runs as user `asterisk`, with most of the disk read-only |

## The code

| File | What it does |
|---|---|
| `install.sh` | Installs or updates. Asks its questions only when there is no `config.json` |
| `webnode.sh` | The `webnode` command: status, password, update, uninstall |
| `webnode/server.py` | https, login, the API, a small WebSocket |
| `webnode/node.py` | Links, scan, buttons, and audio to and from the node |
| `webnode/voice.py` | Microphone clean-up, leveling and timing |
| `webnode/setup_node.py` | Edits AllStar's settings, and undoes it |
| `webnode/index.html` | The whole web page: HTML, CSS and JavaScript in one file |

It uses only Python's standard library and numpy, and plain JavaScript with no build step. Keep it that way
unless there's a strong reason: it's why the install is one line.

**API.** `POST /api/login` with `{"password"}` returns `{"token"}`. The other calls send
`Authorization: Bearer <token>`:

| Call | Body |
|---|---|
| `GET /api/status` | none. The page asks for this over and over |
| `POST /api/connect` | `{"node": "2000"}` |
| `POST /api/disconnect` | `{}` (also stops a scan) |
| `POST /api/scan` | `{"nodes": ["2000", "2001"]}` |
| `POST /api/level` | `{"level": 42}`, 5 to 100 |
| `POST /api/buttons` | `{"action": "add" or "delete", "name", "node"}` |

**WebSockets.** The first message is the token, as text.
- `/api/talk`: wait for `{"state": "on"}`, send 16 kHz 16-bit mono sound as binary, then the text `end`.
- `/api/listen`: sends 8 kHz 16-bit mono sound as binary, only while someone is talking.

**USRP.** Packets are a 32-byte header (`USRP`, then 7 big-endian integers, the 3rd is 1 while keyed) and 160
samples of 8 kHz 16-bit little-endian sound, every 20 ms. Asterisk listens on UDP 32001 and sends to 34001.

## Things that must stay true

Each of these is there for a reason. If a change touches one, tell the person.

- **One talk link at a time, never next to scan links.** Two would join those nodes together, and everyone
  on one would hear the other. `connect` drops the others and checks that they're gone before it links.
- **Scan links are monitor-only** (`ilink 2`); talk links are `ilink 3`; `ilink 1` drops one.
- **AllStar silently loses a command that comes right behind another.** `order()` leaves a gap, and the
  callers check the result and send lost commands again. Don't send `rpt cmd` any other way.
- **It always unkeys:** on release, after 1.5 s without sound (`GAP_S`), after 120 s (`MAX_S`), and at start-up.
- **Only home network and VPN addresses get in** (`PRIVATE` in `server.py`), and only over https. Browsers
  allow the microphone only on https.
- **Every change to AllStar's settings can be undone.** Added lines sit between `;webnode-start` and
  `;webnode-end`, and replaced lines start with `;webnode-was:`. `undo()` must give back the same file.
- **Passwords go to programs on standard input**, never on the command line, where others could see them.
- **Text from people is shown as plain text** on the page (`el()`), never as HTML.
- **Running `install.sh` again is an update** and must keep the person's settings.

## Making a change

To try a change on the node, run the installer from your own copy. It uses the files next to it:

```
git clone https://github.com/kg5hfl/allstar-web-node.git
cd allstar-web-node
sudo ./install.sh
```

`sudo webnode update` always fetches the version on GitHub, so it replaces local changes. **If you fork the
project**, change `kg5hfl/allstar-web-node` in `install.sh` (twice), `webnode.sh` and `README.md` to your own.

**Tests**

- `tests/setup_test.py` checks the settings changes. Safe: it reads a folder with copies of ASL3's original
  `rpt.conf`, `modules.conf` and `rpt_http_registrations.conf`, and changes nothing.
- `tests/node_test.py` checks everything else for real. **Only on a throwaway machine** with a private node
  number such as 1998, never on a node in use. It adds pretend nodes, restarts Asterisk, transmits and scans.
  How to run it is at the top of the file.

If you can't run a test, say so. Don't say something works when it hasn't been tried.

**Style:** short plain words on the page and in messages, no jargon. Every button has a `title` that says what
it does. The page has to fit a phone.

## Tried and not tried

Tested on Debian 13 (amd64) with ASL3 3.19 and pretend nodes. **Not tried yet:** a Raspberry Pi, Debian 12,
and registering a real node with this installer. If you find out, please open an issue on GitHub.

AllStarLink's own manual is at <https://allstarlink.github.io>. Look things up there instead of guessing.
