#!/bin/sh
# Vendors the panel-control contract at the tag in contract.version into contract/ (tests excluded) and
# copies catalog.json into panel_control_server/core/ (core/ must work alone when vendored by a host).
#   sh sync-contract.sh            update contract/ from the tag
#   sh sync-contract.sh --check    fail when contract/ differs from the tag (run in CI)
# CONTRACT_SRC overrides the source repo (a local clone works too).
set -eu
here=$(cd "$(dirname "$0")" && pwd)
ver=$(tr -d ' \n' < "$here/contract.version")
tmp=$(mktemp -d); trap 'rm -rf "$tmp"' EXIT
git -c advice.detachedHead=false clone -q --depth 1 --branch "$ver" "${CONTRACT_SRC:-https://github.com/panel-control/contract.git}" "$tmp/c"
rm -rf "$tmp/c/.git" "$tmp/c/tests"
if [ "${1:-}" = --check ]; then
  diff -r "$tmp/c" "$here/contract" >/dev/null && cmp -s "$tmp/c/catalog.json" "$here/panel_control_server/core/catalog.json" \
    || { echo "contract/ or core/catalog.json differs from $ver: run sh sync-contract.sh"; exit 1; }
  echo "contract/ matches $ver"
else
  mkdir -p "$here/contract"; rsync -a --delete "$tmp/c/" "$here/contract/"
  cp "$tmp/c/catalog.json" "$here/panel_control_server/core/catalog.json"; echo "contract/ synced to $ver"
fi
