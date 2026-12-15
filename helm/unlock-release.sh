#!/usr/bin/env bash
# Frees a release that a killed helm left locked, before deploy-app's `helm upgrade`.
#
#   helm/unlock-release.sh <namespace> <release> [stale minutes, default 70]
#
# helm marks the newest revision pending-upgrade (or pending-rollback, pending-install) while it
# works, and clears that when it is done. If the job running helm is killed first (the old
# `--atomic --timeout 55m` deploys ran into the job's 1 h limit, rolling back), the mark stays,
# and every later upgrade fails with "another operation (install/upgrade/rollback) is in
# progress". A mark older than `stale minutes` (more than any job may run) cannot belong to a
# running helm: then this rolls back, without waiting, to the newest revision that was deployed,
# which clears it; the upgrade right after applies the new version on top. A newer mark is left
# alone (another deploy may still be running) and this fails, saying so. Needs only helm.
set -u
ns=$1 release=$2 stale=${3:-70}

field() { sed -n "s/.*\"$1\":\"\\{0,1\\}\\([^\",}]*\\).*/\\1/p"; }
# helm history as one revision per line, oldest first
history=$(helm history "$release" -n "$ns" --max 30 -o json 2>/dev/null | sed 's/},{/}\n{/g') || true
if [ -z "$history" ]; then
  echo "No release $release yet: nothing to unlock."
  exit 0
fi
last=$(printf '%s\n' "$history" | tail -n 1)
status=$(printf '%s' "$last" | field status)
revision=$(printf '%s' "$last" | field revision)
case "$status" in
  pending-*) ;;
  *) echo "Release $release: revision $revision is $status, not locked."; exit 0 ;;
esac

# Its age, from "updated" (RFC 3339, e.g. 2026-12-07T01:00:12.123+00:00 or ...Z)
updated=$(printf '%s' "$last" | field updated)
stamp=$(printf '%s' "$updated" | sed -nE 's/^([0-9]{4}-[0-9]{2}-[0-9]{2})T([0-9]{2}:[0-9]{2}:[0-9]{2}).*$/\1 \2/p')
offset=0
if [[ $updated =~ ([+-])([0-9]{2}):([0-9]{2})$ ]]; then
  offset=$(( (10#${BASH_REMATCH[2]} * 60 + 10#${BASH_REMATCH[3]}) * 60 ))
  [ "${BASH_REMATCH[1]}" = - ] && offset=$(( -offset ))
fi
if ! epoch=$(date -u -d "$stamp" +%s 2>/dev/null) || [ -z "$stamp" ]; then
  echo "Release $release is locked ($status, revision $revision), but its time '$updated' could not be read: not touching it."
  exit 1
fi
age=$(( ($(date -u +%s) - (epoch - offset)) / 60 ))
if [ "$age" -lt "$stale" ]; then
  echo "Release $release is locked ($status, revision $revision) since $age min: another deploy may still be running."
  echo "Retry this job once it is over (at the latest $((stale - age)) min from now)."
  exit 1
fi

good=$(printf '%s\n' "$history" | grep '"status":"deployed"' | tail -n 1 | field revision)
[ -z "$good" ] && good=$(printf '%s\n' "$history" | grep '"status":"superseded"' | tail -n 1 | field revision)
if [ -z "$good" ]; then
  echo "Release $release is locked ($status, revision $revision, $age min) and was never deployed: not touching it."
  echo "Someone with access to the namespace has to look (helm history $release -n <namespace>)."
  exit 1
fi
echo "Release $release has been locked for $age min ($status, revision $revision): a killed deploy left it. Rolling back to revision $good to free it."
helm rollback "$release" "$good" -n "$ns"
