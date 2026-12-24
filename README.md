# AllStar Web Node

**Talk and listen on AllStarLink from a web page. No radio needed.**

Put this on a Raspberry Pi or an old PC at home. Then open a web page on any computer or phone in
the house, pick a node, and hold the button to talk.

![The web page](docs/page.png)

- Big push-to-talk button (or the space bar)
- One-click buttons for your favorite nodes, which you add yourself
- Scan up to 10 nodes at once and jump in with **Talk here**
- Evens out your microphone, so you sound about as loud on any computer or phone
- A courtesy beep and squelch tail when the other station unkeys (only you hear it)
- Works in the browser: nothing to install on your phone or computer

**You need an amateur radio license.** What you say goes out over real repeaters.

---

## What you need

1. **A free AllStarLink account with a node number.** See [Get a node number](#get-a-node-number) below.
   Do this first: they check your license by hand, which can take a day.
2. **A machine that stays on**, one of these:
   - a **Raspberry Pi** 3, 4, 5 or Zero 2 W, with AllStarLink's
     [ready-made Pi image](https://allstarlink.github.io/install/pi-appliance/), or
   - **any 64-bit PC** (or virtual machine) with [Debian 13](https://www.debian.org/download) installed.
     It doesn't need a desktop.
3. **A microphone** on the computer or phone you'll talk from.

Do you already have an AllStar node (ASL3)? You can install this right on it. Use a **second node
number** if you want to keep its radio working.

## Install

**Step 1.** Open a terminal on the Pi or PC. From another computer you can do that with
`ssh yourname@its-address`.

**Step 2.** Paste this line and press Enter:

```
curl -fsSL https://raw.githubusercontent.com/kg5hfl/allstar-web-node/main/install.sh | sudo bash
```

Copy it exactly as it is. The web address in it is where the program is downloaded from, so it's the same
for everyone. Your own node number comes in the next step.

(If it says `curl: command not found`, run `sudo apt install -y curl` first.)

**Step 3.** Answer the questions:

| It asks for | What to type |
|---|---|
| Your AllStar node number | The number AllStarLink gave you |
| Password for that node | The **node's** password, from allstarlink.org: Portal > Node Settings > **Show**. It is *not* the one you sign in with |
| Page password | Make one up, 8 characters or more. **Anyone who has it can transmit on your node** |

If AllStar isn't on the machine yet, it offers to install that too.

**Step 4.** When it's done, it shows three OKs and an address like `https://192.168.1.50:8443`. Open that
address on any computer or phone at home.

> **The browser will warn you that the connection isn't private.** That's normal here. Your node made its
> own certificate, and browsers only trust ones they know. Choose **Advanced**, then **Continue** (or
> **Proceed**). You only do this once on each device.

**Step 5.** Log in with your page password. The first time you talk, the browser asks to use the
microphone: choose **Allow**.

## Using it

- **Connect:** type a node number and press **Connect**. It turns the sound on for you.
- **Talk:** hold the big button, or the space bar on a computer. Wait for it to turn red and say
  **ON THE AIR**. Let go to unkey.
- **Save a favorite:** press **Edit buttons**, type a name and node number, and press **Add button**.
- **Scan:** listens to all your favorites at once. They can't hear you, or each other. Press **Talk here**
  next to one to connect to it alone.
- **Too loud or too quiet on the air?** Open **Sound settings** and move **Transmit level**.
- **Not sure what a button does?** On a computer, rest the mouse on it.

It connects to one node at a time on purpose. Being connected to two would join them together, and
everyone on one would hear everyone on the other.

**You are the control operator.** Say your call sign as your rules require (in the US, at least every 10
minutes and at the end). This program does not identify for you.

It unkeys by itself if your connection drops, if you switch to another window, or after 2 minutes.

## Get a node number

From [AllStarLink's own guide](https://allstarlink.github.io/basics/portal/):

1. Go to [allstarlink.org](https://www.allstarlink.org), sign up, and upload a copy of your license.
   Approval can take about a day.
2. Sign in and open **Portal > Server Settings**. Choose **Proceed with Server Setup**.
3. Open **Portal > Node Settings > Manage node numbers**, then **Get my node number**.
4. The node's password is on **Portal > Node Settings**: click **Show**.

A brand-new number can take a few minutes, sometimes longer, before other nodes accept it.

## Away from home

The page only answers your home network and VPN addresses, on purpose. **Don't open port 8443 to the
internet.** Use a VPN to your home, such as WireGuard on your router, or
[Tailscale](https://tailscale.com) on the node and on your phone.

## If something's wrong

Run this on the node first. It checks everything and says what's wrong:

```
sudo webnode
```

| Problem | Try this |
|---|---|
| The page doesn't open | Type the whole address, with `https://` at the start and `:8443` at the end. Be on the same network as the node |
| "Isn't registered with AllStarLink yet" | Wait 5 minutes. If it stays, the node password is wrong: [start over](#remove-it) and type it again |
| "Didn't answer" when you connect | That node may be off or not taking calls. Try another. If your number is brand new, wait an hour |
| They can't hear you | Watch the green bar while you talk. If it doesn't move, the wrong microphone is chosen, or it's muted |
| You can't hear them | Check that **Monitor** says on, and the volume on the page and on the device |
| "No microphone" | Allow the microphone for this page in the browser's settings, then reload the page |
| Forgot the page password | `sudo webnode password` |
| It worked for days, then calls stopped connecting | AllStarLink's manual says to [forward UDP port 4569](https://allstarlink.github.io/install/ports-services/) on your router to the node. This has worked without it for the author, but their advice is to do it. Other nodes can then connect to you |

## Update it

```
sudo webnode update
```

Your settings and buttons are kept.

## Remove it

```
sudo webnode uninstall
```

This puts your AllStar settings back the way they were. AllStar itself stays.

---

## Get help from an AI

[AGENTS.md](AGENTS.md) is a handoff that tells an AI how this works, what to check, and what not to break.

- **For help installing or fixing it:** paste this into your AI's chat, then say what's wrong:

  ```
  I'm using AllStar Web Node. Read this first, then help me one step at a time:
  https://raw.githubusercontent.com/kg5hfl/allstar-web-node/main/AGENTS.md
  ```

  If it says it can't open links, open that address yourself and paste the text in.
- **To change the program:** download this project and open the folder in your AI coding tool. Claude Code and
  many others read the handoff by themselves. If yours doesn't, tell it to read `AGENTS.md` first.

**Never paste your node password or page password into an AI chat.** It doesn't need them.

## For the curious

AllStarLink's software (ASL3) normally talks to a radio through a sound card. It can also send its sound
over the network, through its *USRP* channel. This program sits on the other end of that, and passes the
sound to and from your browser.

```
your browser  <-- https -->  this program  <-- USRP, same machine -->  ASL3 node  <-->  AllStarLink
```

| File | What it is |
|---|---|
| `install.sh` | The installer. Read it before you run it, if you like |
| `webnode/server.py` | The web server and log in |
| `webnode/node.py` | Connecting, scanning, and the sound to and from the node |
| `webnode/voice.py` | Evens out your voice |
| `webnode/index.html` | The web page |
| `webnode/setup_node.py` | Changes the ASL3 settings, and puts them back |
| `AGENTS.md` | The handoff for AI assistants |

What it changes on the machine:

- `/etc/asterisk/rpt.conf`, `modules.conf` and `rpt_http_registrations.conf`. Everything it adds sits
  between `;webnode-start` and `;webnode-end`, and lines it turns off start with `;webnode-was:`. Copies
  from before are in `/etc/webnode/backup`.
- It adds a service called `webnode`, which runs as the `asterisk` user, not as root.
- If `firewalld` or `ufw` is on, it opens port 8443 in it.

Your page password is stored scrambled (hashed), never as you typed it. Your node password goes only to
AllStarLink and into ASL3's own settings file.

Tested on Debian 13 on a PC (amd64) with ASL3 3.19. Raspberry Pi and Debian 12 should work the same but
**haven't been tried yet**. If you try one, please open an issue and say how it went.

## Credits and license

- Made with [Claude Code](https://claude.com/claude-code).
- Runs on [AllStarLink](https://www.allstarlink.org) ASL3. This is a separate project, not made or
  supported by AllStarLink.
- Squelch sound: ["Radio Sign Off / Squelch"](https://freesound.org/s/524205) by JovianSounds (CC0).
- [MIT license](LICENSE): use it, change it, share it. No warranty.
