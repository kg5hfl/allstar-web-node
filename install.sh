#!/bin/bash
# AllStar Web Node installer. Run it with:
#   curl -fsSL https://raw.githubusercontent.com/kg5hfl/allstar-web-node/main/install.sh | sudo bash
# Safe to run again: it updates the program and keeps your settings.

main() {
  set -euo pipefail
  REPO=kg5hfl/allstar-web-node
  PORT=8443
  say()   { printf '\n\033[1m%s\033[0m\n' "$*"; }
  die()   { printf '\n\033[31m%s\033[0m\n' "$*" >&2; exit 1; }
  ask()   { local a; read -rp "$1" a </dev/tty || a=""; printf '%s' "$a"; }
  askpw() { local a; read -rsp "$1" a </dev/tty || a=""; echo >/dev/tty; printf '%s' "$a"; }
  yes_to(){ [ "${WEBNODE_YES:-}" = 1 ] && return 0; case "$(ask "$1 (y/n) ")" in [yY]*) return 0;; *) return 1;; esac; }
  setup() { python3 -B "$SRC/webnode/setup_node.py" "$@"; }

  [ "$(id -u)" = 0 ] || die "Run it with sudo in front."
  . /etc/os-release
  case "${ID:-}:${VERSION_ID:-}" in
    debian:12|debian:13) ;;
    *) die "This needs Debian 12 or 13. This machine has ${PRETTY_NAME:-something else}. See the README.";;
  esac
  case "$(dpkg --print-architecture)" in amd64|arm64) ;; *) die "AllStar needs a 64-bit system.";; esac

  # ---- the program's files: next to this script, or fetched from GitHub
  SRC=$(cd "$(dirname "${BASH_SOURCE[0]:-/nonexistent/x}")" 2>/dev/null && pwd || true)
  TMP=$(mktemp -d)                              # the system clears it out by itself
  if [ ! -f "$SRC/webnode/server.py" ]; then
    say "Getting AllStar Web Node..."
    curl -fsSL "https://github.com/$REPO/archive/refs/heads/main.tar.gz" | tar xz -C "$TMP" --strip-components=1 \
      || die "Couldn't download it from GitHub."
    SRC=$TMP
  fi

  # ---- AllStar itself (the official ASL3 packages)
  if ! dpkg -s asl3 >/dev/null 2>&1; then
    say "AllStar (ASL3) isn't on this machine yet."
    yes_to "Install it now from AllStarLink's own site? It takes a few minutes." || die "Nothing was installed."
    export DEBIAN_FRONTEND=noninteractive
    apt-get update -q
    apt-get install -y -q curl ca-certificates
    curl -fsSL -o "$TMP/asl.deb" "https://repo.allstarlink.org/public/asl-apt-repos.deb${VERSION_ID}_all.deb" \
      || die "Couldn't reach AllStarLink's site."
    dpkg -i "$TMP/asl.deb"
    apt-get update -q
    apt-get install -y -q asl3
  fi
  [ -f /etc/asterisk/rpt.conf ] || die "Can't find /etc/asterisk/rpt.conf. Is ASL3 installed properly?"
  if ! python3 -c 'import numpy' 2>/dev/null || ! command -v openssl >/dev/null || ! command -v curl >/dev/null; then
    say "Installing a few small helpers..."
    apt-get update -q
    DEBIAN_FRONTEND=noninteractive apt-get install -y -q python3-numpy openssl curl
  fi

  # ---- questions, only the first time
  install -d -m 750 -o root -g asterisk /etc/webnode
  if [ ! -f /etc/webnode/config.json ]; then
    say "Three questions, then it does the rest."
    NODE=${WEBNODE_NODE:-}
    while ! [[ "$NODE" =~ ^[1-9][0-9]{3,6}$ ]]; do NODE=$(ask "Your AllStar node number: "); done
    HAS=$(setup state "$NODE")
    if [ "${HAS%% *}" = radio ]; then
      echo; echo "Node $NODE is already set up here with a radio (${HAS#* })."
      echo "Going on turns it into a radioless node. The radio stops working until you uninstall this."
      echo "To keep the radio, stop here and get another node number from allstarlink.org."
      yes_to "Turn node $NODE into a radioless node?" || die "Nothing was changed."
    fi
    PASS=""
    if [ "$NODE" -ge 2000 ] && ! setup registered "$NODE"; then
      echo
      echo "Now the NODE's password. It is not the one you sign in to allstarlink.org with."
      echo "To find it: sign in there, open Portal > Node Settings, and click Show next to your node."
      while :; do
        PASS=${WEBNODE_NODE_PASSWORD:-$(askpw "Password for node $NODE (nothing shows while you type): ")}
        if ! [[ "$PASS" =~ ^[^[:space:]\;@]+$ ]]; then
          echo "That's empty, or has a space, ; or @ in it."
          [ -z "${WEBNODE_NODE_PASSWORD:-}" ] || exit 1
          continue
        fi
        echo "Checking it with AllStarLink..."
        R=$(printf '%s\n' "$PASS" | setup check "$NODE")
        case "$R" in
          ok) echo "Good."; break;;
          unknown*) echo "Couldn't check it (${R#* }). Going on with it anyway."; break;;
          *) echo "AllStarLink said no: ${R#* }"; [ -z "${WEBNODE_NODE_PASSWORD:-}" ] || exit 1;;
        esac
      done
    fi
    echo
    echo "Last one: make up a password for the web page. Anyone who has it can transmit on your node."
    PAGE=${WEBNODE_PAGE_PASSWORD:-}
    while [ "${#PAGE}" -lt 8 ]; do
      PAGE=$(askpw "Page password, 8 characters or more: ")
      if [ "${#PAGE}" -lt 8 ]; then echo "Too short."
      elif [ "$PAGE" != "$(askpw "Same again: ")" ]; then echo "They don't match. Try again."; PAGE=""; fi
    done
    say "Setting up node $NODE..."
    printf '%s\n' "$PASS" | setup apply "$NODE"
    printf '%s\n' "$PAGE" | setup page "$NODE" "$PORT"
    unset PASS PAGE
    systemctl enable -q asterisk
    systemctl restart asterisk
  else
    NODE=$(setup get node); PORT=$(setup get port)
    say "Updating. Your settings stay as they are..."
  fi

  # ---- the certificate for https (browsers allow the microphone only over https)
  if [ ! -f /etc/webnode/key.pem ]; then
    (umask 027; openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:prime256v1 -nodes -days 3650 \
      -subj "/CN=$(hostname)" -addext "subjectAltName=DNS:$(hostname),DNS:$(hostname).local" \
      -keyout /etc/webnode/key.pem -out /etc/webnode/cert.pem 2>/dev/null)
    chgrp asterisk /etc/webnode/key.pem /etc/webnode/cert.pem
    chmod 640 /etc/webnode/key.pem /etc/webnode/cert.pem
  fi

  # ---- the program
  install -d /opt/webnode
  install -m 644 "$SRC"/webnode/{server,node,voice,setup_node}.py "$SRC/webnode/index.html" /opt/webnode/
  install -m 755 "$SRC/webnode.sh" /usr/local/bin/webnode
  install -m 644 "$SRC/webnode.service" /etc/systemd/system/webnode.service
  systemctl daemon-reload
  systemctl enable -q webnode
  systemctl restart webnode
  if systemctl is-active -q firewalld; then
    firewall-cmd -q --permanent --add-port="$PORT/tcp" && firewall-cmd -q --reload
  elif command -v ufw >/dev/null && ufw status | grep -q "^Status: active"; then
    ufw allow "$PORT/tcp" >/dev/null
  fi

  # ---- does it work?
  say "Checking..."
  for _ in $(seq 30); do
    sleep 1
    curl -fsk -o /dev/null "https://127.0.0.1:$PORT/" && asterisk -rx "rpt localnodes" 2>/dev/null | grep -qw "$NODE" && break
  done
  /usr/local/bin/webnode status
}
main "$@"
