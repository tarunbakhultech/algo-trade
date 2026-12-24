#!/usr/bin/env bash
# Puts the paper trading bot on any Ubuntu server:
#   curl -fsSL https://raw.githubusercontent.com/tarunbakhultech/algo-trade/main/server/setup.sh -o setup.sh && sudo bash setup.sh
# Asks for the keys with hidden input and keeps them only on this server, in
# /etc/algo-trade.env (readable by root). Run it again to change a key.
set -euo pipefail
REPO=tarunbakhultech/algo-trade
DIR=/opt/algo-trade
ENV=/etc/algo-trade.env
[ "$(id -u)" = 0 ] || { echo "Please run with sudo."; exit 1; }

old() { [ -f "$ENV" ] && sed -n "s/^$1=//p" "$ENV" || true; }
ask() {  # name, text, required
  local cur v; cur=$(old "$1")
  read -rsp "$2${cur:+ [Enter = keep the current one]}: " v </dev/tty; echo
  v=${v:-$cur}
  if [ -z "$v" ] && [ "$3" = yes ]; then echo "This one is needed."; exit 1; fi
  printf '%s=%s\n' "$1" "$v" >> "$TMP"
}
TMP=$(mktemp); chmod 600 "$TMP"; trap 'rm -f "$TMP"' EXIT
echo "Keys are not shown while you paste them."
ask GH_TOKEN "GitHub token (only this repo, Contents: read and write)" yes
ask UPSTOX_ACCESS_TOKEN "Upstox token" yes
ask GEMINI_API_KEY "Gemini key (free, optional, Enter to skip)" no
ask ANTHROPIC_API_KEY "Anthropic key (optional, Enter to skip)" no
echo "GITHUB_REPOSITORY=$REPO" >> "$TMP"
install -m 600 "$TMP" "$ENV"

export DEBIAN_FRONTEND=noninteractive
apt-get update -q && apt-get install -y -q git python3 python3-pip tzdata curl
if ! python3 -c 'import sys; sys.exit(sys.version_info < (3, 10))'; then echo "Python 3.10+ needed (use Ubuntu 22.04 or 24.04)."; exit 1; fi
python3 -m pip install -q "anthropic==2.25.0" 2>/dev/null || python3 -m pip install -q --break-system-packages "anthropic==2.25.0" \
  || echo "Claude package not installed; the bot runs on its rules."

set -a; . "$ENV"; set +a
# git reads the token from the environment, it is never written into the repo folder
HELPER='!f() { echo username=x-access-token; echo "password=$GH_TOKEN"; }; f'
systemctl stop algo-trade 2>/dev/null || true
[ -d "$DIR/.git" ] || git -c credential.helper="$HELPER" clone -q "https://github.com/$REPO.git" "$DIR"
[ -d "$DIR/data/.git" ] || git -c credential.helper="$HELPER" clone -q --branch data --single-branch "https://github.com/$REPO.git" "$DIR/data"
for d in "$DIR" "$DIR/data"; do
  git -C "$d" config credential.helper "$HELPER"
  git -C "$d" config user.name algo-trade-bot
  git -C "$d" config user.email "41898282+github-actions[bot]@users.noreply.github.com"
done
git -C "$DIR/data" push -q --dry-run origin HEAD:data || { echo "GitHub refused the token: it needs Contents read and write on $REPO."; exit 1; }

cat > /etc/systemd/system/algo-trade.service <<UNIT
[Unit]
Description=TarunAlgo paper trading bot
After=network-online.target
Wants=network-online.target
[Service]
EnvironmentFile=$ENV
ExecStart=/bin/bash $DIR/server/bot.sh
Restart=always
RestartSec=20
[Install]
WantedBy=multi-user.target
UNIT
systemctl daemon-reload
systemctl enable -q --now algo-trade
sleep 5
systemctl is-active algo-trade && echo "Ho gaya. Bot chal raha hai. Log dekhne ke liye: journalctl -u algo-trade -f"
