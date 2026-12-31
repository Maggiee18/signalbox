#!/bin/sh
# backup.sh every-day | once | restore FILE
# Sign in sessions are left out, so a backup never holds a way into the dashboard.
set -eu
umask 077
cd /backups

once() {
    name="signalbox-$(date -u +%Y%m%d-%H%M%S).dump"
    pg_dump --format=custom --no-owner --exclude-table-data=sessions --file="$name.part"
    pg_restore --list "$name.part" >/dev/null  # readable, or it doesn't count
    mv "$name.part" "$name"
    # keep the newest 7
    ls -1 signalbox-*.dump | sort -r | tail -n +8 | while read -r old; do rm -- "$old"; done
    echo "Saved $name"
}

restore() {
    file=$(basename -- "$1")
    # The whole file is read before anything is touched
    echo "DROP SCHEMA public CASCADE; CREATE SCHEMA public;" >/tmp/restore.sql
    pg_restore --no-owner --file=- "$file" >>/tmp/restore.sql
    # One transaction: it all works, or nothing changes
    psql --quiet --no-psqlrc --single-transaction --set=ON_ERROR_STOP=1 --file=/tmp/restore.sql >/dev/null
    echo "Restored $file"
}

case "${1:-}" in
    every-day) while true; do sh "$0" once || echo "BACKUP FAILED"; sleep 86400; done ;;
    once) once ;;
    restore) restore "${2:?Give the name of a file in backups}" ;;
    *) echo "Use: every-day, once or restore FILE" >&2; exit 2 ;;
esac
