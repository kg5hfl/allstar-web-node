#!/bin/bash
# webnode: status | password | update | uninstall
PY="python3 -B /opt/webnode/setup_node.py"
[ "$(id -u)" = 0 ] || exec sudo "$0" "$@"
NODE=$($PY get node 2>/dev/null); PORT=$($PY get port 2>/dev/null)
[ -n "$NODE" ] && [ -n "$PORT" ] || { echo "AllStar Web Node isn't set up here. Run the installer again (see the README)."; exit 1; }

registered() { asterisk -rx "rpt show registrations" 2>/dev/null | grep -w "$NODE" | grep -v "Not Registered" | grep -q "Registered"; }

case "${1:-status}" in
status)
  bad=0
  ok() { printf '  \033[32mOK\033[0m   %s\n' "$1"; }
  no() { printf '  \033[31mNO\033[0m   %s\n' "$1"; bad=1; }
  if curl -fsk -o /dev/null --max-time 5 "https://127.0.0.1:$PORT/"; then ok "The web page is running"
  else no "The web page isn't running. To see why: sudo journalctl -u webnode -n 20"; fi
  if asterisk -rx "rpt localnodes" 2>/dev/null | grep -qw "$NODE"; then ok "AllStar is running node $NODE"
  else no "AllStar isn't running node $NODE. To see why: sudo journalctl -u asterisk -n 20"; fi
  if [ "$NODE" -lt 2000 ]; then ok "Private node: it doesn't register with AllStarLink"
  else
    for _ in $(seq 20); do registered && break; sleep 1; done
    if registered; then ok "Node $NODE is registered with AllStarLink"
    else no "Node $NODE isn't registered with AllStarLink yet. Wait 5 minutes, then run: sudo webnode"; fi
  fi
  echo; echo "Open this on a computer or phone on your home network:"
  for ip in $(hostname -I); do case "$ip" in *:*) ;; *) printf '    \033[1mhttps://%s:%s\033[0m\n' "$ip" "$PORT";; esac; done
  echo "The first time, the browser warns about the certificate. That's normal:"
  echo "choose Advanced, then Continue (or Proceed)."
  exit $bad;;
password)
  read -rsp "New page password, 8 characters or more: " A </dev/tty; echo
  [ "${#A}" -ge 8 ] || { echo "Too short. Nothing was changed."; exit 1; }
  read -rsp "Same again: " B </dev/tty; echo
  [ "$A" = "$B" ] || { echo "They don't match. Nothing was changed."; exit 1; }
  printf '%s\n' "$A" | $PY page "$NODE" "$PORT" && systemctl restart webnode && echo "Done. Every browser has to log in again.";;
update)
  curl -fsSL https://raw.githubusercontent.com/kg5hfl/allstar-web-node/main/install.sh | bash;;
uninstall)
  if [ "${WEBNODE_YES:-}" != 1 ]; then
    read -rp "Remove AllStar Web Node and put your AllStar settings back as they were? (y/n) " A </dev/tty
    case "$A" in [yY]*) ;; *) echo "Nothing was changed."; exit;; esac
  fi
  systemctl disable -q --now webnode
  $PY restore
  if systemctl is-active -q firewalld; then
    firewall-cmd -q --permanent --remove-port="$PORT/tcp" && firewall-cmd -q --reload
  elif command -v ufw >/dev/null; then ufw delete allow "$PORT/tcp" >/dev/null 2>&1; fi
  rm -f /etc/webnode/config.json /etc/webnode/cert.pem /etc/webnode/key.pem /etc/systemd/system/webnode.service
  rm -rf /opt/webnode /var/lib/webnode
  systemctl daemon-reload; systemctl restart asterisk
  echo "Removed. AllStar itself is still here."
  echo "Copies of your AllStar settings from before: /etc/webnode/backup"
  rm -f /usr/local/bin/webnode;;
*) echo "Use: sudo webnode [status | password | update | uninstall]"; exit 1;;
esac
