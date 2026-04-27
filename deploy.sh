#!/usr/bin/env bash
# Deploy to root@88.99.168.111:/opt/jackbox-neuro
#
# Usage:
#   ./deploy.sh             — rsync source + reinstall deps + restart service
#   ./deploy.sh setup       — first-time setup (run after the very first rsync)
#   ./deploy.sh restart     — just restart services
#   ./deploy.sh logs        — tail journalctl
set -euo pipefail

HOST="root@88.99.168.111"
REMOTE_PATH="/opt/jackbox-neuro"
LOCAL_PATH="$(cd "$(dirname "$0")" && pwd)"

case "${1:-deploy}" in
	deploy)
		echo "Syncing source to $HOST:$REMOTE_PATH …"
		ssh "$HOST" "mkdir -p $REMOTE_PATH"
		rsync -az --delete \
			--exclude '.venv/' \
			--exclude '__pycache__/' \
			--exclude '*.pyc' \
			--exclude '.env' \
			--exclude '*.db' \
			--exclude '*.db-wal' \
			--exclude '*.db-shm' \
			--exclude '.git/' \
			--exclude 'node_modules/' \
			--exclude '.claude/' \
			"$LOCAL_PATH/" "$HOST:$REMOTE_PATH/"

		echo "Reinstalling Python deps …"
		ssh "$HOST" "cd $REMOTE_PATH && [ -d .venv ] || python3 -m venv .venv && .venv/bin/pip install --quiet --upgrade pip && .venv/bin/pip install --quiet -e ."

		echo "Restarting services …"
		ssh "$HOST" "systemctl restart jackbox-neuro-mock jackbox-neuro jackbox-neuro-fakechat 2>/dev/null || systemctl restart jackbox-neuro-mock jackbox-neuro"
		ssh "$HOST" "systemctl --no-pager status jackbox-neuro | head -10"
		;;

	setup)
		echo "Running first-time setup on $HOST …"
		ssh "$HOST" "cd $REMOTE_PATH && bash scripts/server-setup.sh"
		echo
		echo "Now SSH in and:"
		echo "  - Append Caddyfile.snippet to /etc/caddy/Caddyfile, reload caddy"
		echo "  - Start services: systemctl start jackbox-neuro-mock jackbox-neuro"
		;;

	restart)
		ssh "$HOST" "systemctl restart jackbox-neuro-mock jackbox-neuro jackbox-neuro-fakechat 2>/dev/null || systemctl restart jackbox-neuro-mock jackbox-neuro"
		ssh "$HOST" "systemctl --no-pager status jackbox-neuro | head -10"
		;;

	logs)
		ssh "$HOST" "journalctl -u jackbox-neuro -f --no-pager"
		;;

	*)
		echo "Usage: $0 [deploy|setup|restart|logs]"
		exit 1
		;;
esac

echo "Done."
