#!/usr/bin/env bash
# Run ONCE on the server (root@88.99.168.111) after the first rsync drop.
# Idempotent — safe to re-run.
set -euo pipefail

REPO=/opt/jackbox-neuro
cd "$REPO"

# Python 3.11+ required. Ubuntu 24.04 ships 3.12 by default.
PY=$(command -v python3.12 || command -v python3.11 || command -v python3)
PYVER=$("$PY" -c 'import sys; print(f"{sys.version_info[0]}.{sys.version_info[1]}")')
if [ "$(printf '%s\n3.11\n' "$PYVER" | sort -V | head -1)" != "3.11" ]; then
	echo "Need Python >= 3.11, found $PYVER at $PY"
	exit 1
fi
echo "Using Python $PYVER ($PY)"

# Ensure venv module + pip are available (some Ubuntu installs need this).
apt-get install -y python3-venv python3-pip >/dev/null

# Venv.
if [ ! -d .venv ]; then
	"$PY" -m venv .venv
fi
.venv/bin/pip install --quiet --upgrade pip
.venv/bin/pip install --quiet -e .

# Env file. Production knobs differ from .env.example — make sure the game
# binds the loopback the Caddyfile snippet expects.
if [ ! -f .env ]; then
	cp .env.example .env
	# Default production tweaks; edit as needed.
	sed -i 's|^HTTP_HOST=.*|HTTP_HOST=127.0.0.1|' .env
	sed -i 's|^HTTP_PORT=.*|HTTP_PORT=8080|' .env
	sed -i 's|^NEURO_SDK_WS_URL=.*|NEURO_SDK_WS_URL=ws://127.0.0.1:8000|' .env
	echo "Wrote default .env — review before starting services."
fi

# Install systemd units.
install -m 0644 systemd/jackbox-neuro.service /etc/systemd/system/jackbox-neuro.service
install -m 0644 systemd/jackbox-neuro-mock.service /etc/systemd/system/jackbox-neuro-mock.service
install -m 0644 systemd/jackbox-neuro-fakechat.service /etc/systemd/system/jackbox-neuro-fakechat.service
systemctl daemon-reload

# Enable services to start on boot. (Not started here; do that manually after
# you've appended Caddyfile.snippet to /etc/caddy/Caddyfile.)
systemctl enable jackbox-neuro-mock.service
systemctl enable jackbox-neuro.service
systemctl enable jackbox-neuro-fakechat.service

echo
echo "Setup done. Next steps on the server:"
echo "  1) Append ./Caddyfile.snippet to /etc/caddy/Caddyfile then: systemctl reload caddy"
echo "  2) Start services:"
echo "       systemctl start jackbox-neuro-mock"
echo "       systemctl start jackbox-neuro"
echo "       systemctl start jackbox-neuro-fakechat   # fake chat for the public demo"
echo "  3) Check: journalctl -u jackbox-neuro -f"
echo "  4) Visit https://quiplash.reyvon.gay/"
