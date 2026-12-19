#!/usr/bin/env bash
# Encrypted backup of what Git doesn't hold: .env + the ts_state volume.
set -euo pipefail
umask 077   # new files are owner-only (600): the old backups were readable by every user
# Encrypts to a GPG public key (no passphrase prompt, so a systemd timer can run it).
# Keep only the public key on the server; keep the private key somewhere else (and off-site).
: "${BACKUP_KEY:?Set BACKUP_KEY to your backup key fingerprint (gpg --list-keys)}"
cd "$(dirname "$0")"

DEST=${BACKUP_DEST:-$HOME/backups/homelab}
PROJECT=$(docker compose config --format json | jq -r .name)   # e.g. "homelab" on the server, "homelab-dev" on your laptop
KEEP=7
STAMP=$(date +%Y-%m-%d_%H%M)
WORK=$(mktemp -d)
trap 'rm -rf "$WORK"' EXIT          # always delete the unencrypted temp files, even on error

mkdir -p "$DEST"

echo "==> Archiving ts_state volume"
docker run --rm \
  -v "${PROJECT}_ts_state:/data:ro" \
  -v "$WORK":/backup \
  --entrypoint tar caddy:2.11.9 \
  czf /backup/ts_state.tgz -C /data .

echo "==> Adding .env"
cp .env "$WORK/env"

echo "==> Bundling and encrypting"
tar czf "$WORK/bundle.tgz" -C "$WORK" ts_state.tgz env
gpg --batch --yes --encrypt --recipient "$BACKUP_KEY" \
    --output "$DEST/$PROJECT-$STAMP.tgz.gpg" "$WORK/bundle.tgz"

echo "==> Keeping the newest $KEEP backups"
find "$DEST" -maxdepth 1 -type f -name "$PROJECT-[0-9]*.tgz.gpg" -printf '%T@ %p\0' |
  sort -zrn |
  cut -z -d' ' -f2- |
  tail -z -n +$((KEEP + 1)) |
  xargs -0 -r rm --

echo "==> Done:"
ls -lht "$DEST"/"$PROJECT"-[0-9]*.tgz.gpg

