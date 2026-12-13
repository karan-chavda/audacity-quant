#!/bin/sh
set -eu
: "${LEDGER_PATH:?Set LEDGER_PATH to a file on the mounted volume}"
DIR=$(dirname "$LEDGER_PATH")
# Refuse to write a ledger on an ephemeral filesystem in cloud mode.
if [ "${AQ_CLOUD:-0}" = 1 ]; then
  [ -n "${RAILWAY_VOLUME_MOUNT_PATH:-}" ] && [ "$DIR" = "$RAILWAY_VOLUME_MOUNT_PATH" ] || { echo 'Persistent Railway volume required'; exit 1; }
fi
mkdir -p "$DIR"
chown 10001:10001 "$DIR"
chmod 700 "$DIR"
# Drop privileges before starting the network-facing app.
exec python -c 'import os; os.setgroups([]); os.setgid(10001); os.setuid(10001); os.execvp("python",["python","/app/app.py"])'
