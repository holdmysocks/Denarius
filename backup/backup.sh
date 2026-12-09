#!/bin/sh
set -e

TIMESTAMP=$(date +"%Y-%m-%d_%H-%M-%S")
RETAIN_DAYS="${BACKUP_RETAIN_DAYS:-30}"

# mktemp makes concurrent/manual backups collision-safe on the shared mount.
# Both intermediate files stay hidden; the completed gzip is atomically renamed.
TEMP_SQL=$(mktemp "/backups/.db-${TIMESTAMP}.sql.XXXXXX")
TEMP_GZIP="${TEMP_SQL}.gz"
UNIQUE_SUFFIX="${TEMP_SQL##*.}"
BACKUP_FILE="/backups/db-${TIMESTAMP}-${UNIQUE_SUFFIX}.sql.gz"

cleanup() {
  rm -f "${TEMP_SQL}" "${TEMP_GZIP}"
}
trap cleanup EXIT HUP INT TERM

echo "[$(date)] Starting backup to ${BACKUP_FILE}"

# Do not pipe pg_dump into gzip: POSIX sh cannot reliably report failure from
# the first pipeline command. Each command must succeed before publication.
pg_dump \
  -h "${POSTGRES_HOST:-postgres}" \
  -U "${POSTGRES_USER:-denarius}" \
  -d "${POSTGRES_DB:-denarius}" \
  --no-password \
  > "${TEMP_SQL}"

gzip -c "${TEMP_SQL}" > "${TEMP_GZIP}"
mv "${TEMP_GZIP}" "${BACKUP_FILE}"
rm -f "${TEMP_SQL}"
trap - EXIT HUP INT TERM

echo "[$(date)] Backup complete: ${BACKUP_FILE} ($(du -sh "${BACKUP_FILE}" | cut -f1))"

# Mirror receipt images. They are immutable files with unique names, so only
# new ones are copied; nothing is re-archived each night.
RECEIPTS_SRC="${RECEIPTS_DIR:-/receipts}"
RECEIPTS_DEST="/backups/receipts"
if [ -d "${RECEIPTS_SRC}" ]; then
  mkdir -p "${RECEIPTS_DEST}"
  COPIED=0
  FAILED=0
  for src in "${RECEIPTS_SRC}"/*.jpg; do
    [ -f "${src}" ] || continue
    name="${src##*/}"
    if [ ! -f "${RECEIPTS_DEST}/${name}" ]; then
      # Copy under a hidden name first so an interrupted run leaves no partial image.
      # A receipt can be deleted in the app between the listing and the copy.
      # One failed copy must not stop the run (set -e) before pruning.
      if cp -p "${src}" "${RECEIPTS_DEST}/.${name}.tmp" \
        && mv "${RECEIPTS_DEST}/.${name}.tmp" "${RECEIPTS_DEST}/${name}"; then
        COPIED=$((COPIED + 1))
      else
        echo "[$(date)] WARNING: could not copy receipt ${name}; skipping it" >&2
        rm -f "${RECEIPTS_DEST}/.${name}.tmp"
        FAILED=$((FAILED + 1))
      fi
    fi
  done
  # A receipt deleted in the app stays in the mirror until it is RETAIN_DAYS
  # old, like the database backups that may still reference it.
  find "${RECEIPTS_DEST}" -type f -name "*.jpg" -mtime "+${RETAIN_DAYS}" | while IFS= read -r mirrored; do
    [ -f "${RECEIPTS_SRC}/${mirrored##*/}" ] || rm -f "${mirrored}"
  done
  find "${RECEIPTS_DEST}" -type f -name ".*.tmp" -mtime +1 -delete
  echo "[$(date)] Receipts mirrored to ${RECEIPTS_DEST} (${COPIED} new, ${FAILED} failed)"
else
  echo "[$(date)] No receipts directory at ${RECEIPTS_SRC}; skipping receipt mirror"
fi

# Prune backups older than RETAIN_DAYS
echo "[$(date)] Pruning backups older than ${RETAIN_DAYS} days"
find /backups -name "db-*.sql.gz" -mtime "+${RETAIN_DAYS}" -delete
echo "[$(date)] Pruning complete"
