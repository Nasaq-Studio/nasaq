#!/bin/sh
# Back up both databases every day into .local/backups, and keep the newest 14 of each.
# "sh /backup.sh now" saves both at once, in place of today's files.
# Only files named auto-* are ever removed. A dump counts after it was read to its end.
set -u
umask 077
now=${1:-}
cd /backups || exit 1

# The shell ignores "set -e" in a function called before "||", so each step is checked.
dump() { # name host user database secret
  today=$(date +%Y%m%d)
  set -- "$@" "auto-$1-$today.dump"
  [ -e "$6" ] && [ "$now" != now ] && return 0
  PGPASSWORD=$(cat "/run/secrets/$5") pg_dump -h "$2" -U "$3" -Fc "$4" >"$6.part" &&
    pg_restore -f /dev/null "$6.part" &&
    mv "$6.part" "$6" || return 1
  echo "$(date '+%F %T') saved $6 ($(wc -c <"$6") bytes)"
  ls -1 auto-"$1"-*.dump | sort -r | tail -n +15 | while read -r old; do rm -- "$old"; done
}

while true; do
  bad=0
  dump nasaq db postgres nasaq db_root || { bad=1; echo "$(date '+%F %T') nasaq backup FAILED"; }
  dump auth auth-db idenplane idenplane auth_db || { bad=1; echo "$(date '+%F %T') auth backup FAILED"; }
  [ "$now" = now ] && exit $bad
  sleep 1800
done
