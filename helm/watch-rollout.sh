#!/usr/bin/env bash
# Watches a release roll out after `helm upgrade` (without --wait), for .gitlab-ci.yml deploy-app.
#
#   helm/watch-rollout.sh <namespace> <release> [minutes, default 45]
#
# Every minute until the release's Deployments are up: the pods and the latest events, so a slow
# deploy says why (Pending: no room on the cluster; ContainerCreating: the volume moving or the
# image pulling; CrashLoopBackOff: the app fails). After `minutes` it describes the stuck pods and
# exits 1, but nothing is undone: the new version stays applied and Kubernetes keeps starting it.
set -u
ns=$1 release=$2 minutes=${3:-45} interval=${WATCH_INTERVAL:-60}

if ! command -v kubectl >/dev/null; then
  echo "No kubectl: not watching. helm status:"
  helm status "$release" -n "$ns" || true
  exit 0
fi

names=$(helm get manifest "$release" -n "$ns" | kubectl get -n "$ns" -f - -o name 2>/dev/null | grep -E '^(deployment|statefulset)' || true)
if [ -z "$names" ]; then
  echo "Could not list the release's Deployments (no access?): not watching. helm status:"
  helm status "$release" -n "$ns" || true
  exit 0
fi
echo "Watching for up to $minutes min:" $names

pods() { kubectl get pods -n "$ns" -o name 2>/dev/null | grep -- "$release" || true; }
deadline=$((SECONDS + minutes * 60))
while :; do
  pending=""
  for name in $names; do
    kubectl rollout status "$name" -n "$ns" --timeout=1s >/dev/null 2>&1 || pending="$pending $name"
  done
  if [ -z "$pending" ]; then
    echo "Rolled out after $((SECONDS / 60)) min:" $names
    kubectl get pods -n "$ns" -o wide 2>&1 | grep -E -- "^NAME|$release" || true
    exit 0
  fi
  echo "--- $(date -u +%H:%M:%S) UTC, waiting for:$pending"
  kubectl get pods -n "$ns" -o wide 2>&1 | grep -E -- "^NAME|$release" || true
  kubectl get events -n "$ns" --sort-by=.lastTimestamp 2>&1 | grep -E -- "^LAST|$release" | tail -n 8 || true
  if [ "$SECONDS" -ge "$deadline" ]; then
    echo "Not up after $minutes min. Nothing was undone: the new version stays applied and Kubernetes keeps trying."
    for pod in $(pods); do
      echo "=== $pod"
      kubectl describe "$pod" -n "$ns" 2>&1 | sed -n '/^Status:/p;/^Events:/,$p' || true
    done
    exit 1
  fi
  sleep "$interval"
done
