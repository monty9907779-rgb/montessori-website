#!/bin/bash
# Hourly server-side static release. Installed to /opt/montessori/auto-deploy.sh
# and run by montessori-auto-deploy.timer (see the unit files next to this one).
#
# Same release as `bash deploy.sh` from a workstation, but built on the server:
#   1. ask GitHub (public repo, no credentials) for the SHA of main
#   2. nothing to do when it equals the last deployed SHA (exit quietly)
#   3. fresh shallow clone -> scripts/package-static.py (Node packager when node
#      exists, identical file list) -> scripts/deploy-static.py, which backs up
#      /opt/montessori/backups/static-<stamp>, runs nginx -t, refreshes the CSP
#      hashes and rolls back on its own failure
#   4. deploy-static.py --refresh-csp, so pages the SEO publisher rendered stay
#      allowed by the CSP
#   5. curl /, /en/, /about/ must return 200, otherwise the backup is restored
# The SEO publisher's files (/opt/seo/*) and every secret are never read or
# written. Output goes to journald: journalctl -u montessori-auto-deploy
set -uo pipefail

REPO_URL="https://github.com/monty9907779-rgb/montessori-website.git"
STATE=/opt/montessori/auto-deploy
SITE=/var/www/montessori-ksa
HOST=montessori-ksa.com
mkdir -p "$STATE"
exec 9>"$STATE/lock"
flock -n 9 || { echo "another run is in progress"; exit 0; }

TMP="$(mktemp -d)"; trap 'rm -rf "$TMP"' EXIT
log() { echo "$*"; }

remote="$(git ls-remote "$REPO_URL" refs/heads/main 2>/dev/null | awk '{print $1}')"
if ! [[ "$remote" =~ ^[0-9a-f]{40}$ ]]; then log "cannot read main from GitHub, nothing changed"; exit 1; fi
last="$(cat "$STATE/last-sha" 2>/dev/null || true)"
failed="$(cat "$STATE/last-failed-sha" 2>/dev/null || true)"
[ "$remote" = "$last" ] && exit 0
if [ "$remote" = "$failed" ]; then log "main $remote already failed once, waiting for a new commit"; exit 0; fi

log "deploying $remote (previous: ${last:-none})"
git clone --quiet --depth 1 --branch main "$REPO_URL" "$TMP/repo" || { log "clone failed"; exit 1; }
cd "$TMP/repo"
[ "$(git rev-parse HEAD)" = "$remote" ] || { log "main moved during clone, retrying next run"; exit 0; }

fail() { log "FAILED: $*"; echo "$remote" > "$STATE/last-failed-sha"; exit 1; }

REL="$TMP/release"
if command -v node >/dev/null 2>&1; then
  node scripts/verify-admin.mjs && node scripts/verify-public-site.mjs && node scripts/asset-versions.mjs --check \
    && node scripts/package-static.mjs "$REL" || fail "node checks/packaging"
else
  python3 scripts/package-static.py "$REL" || fail "python packaging"
fi

out="$(python3 "$REL/deploy-static.py" "$REL" 2>&1)"; rc=$?
echo "$out"
backup="$(printf '%s\n' "$out" | sed -n 's/.*BACKUP=//p' | tail -1)"
if [ $rc -ne 0 ]; then fail "deploy-static.py exited $rc (it restores its own backup)"; fi

python3 "$REL/deploy-static.py" --refresh-csp || fail "--refresh-csp"

check() {
  local path="$1" code i
  for i in 1 2 3; do
    code="$(curl -sk -o /dev/null -m 20 -w '%{http_code}' --resolve "$HOST:443:127.0.0.1" "https://$HOST$path")"
    [ "$code" = 200 ] && { log "check $path -> 200"; return 0; }
    sleep 3
  done
  log "check $path -> $code"; return 1
}
if check / && check /en/ && check /about/; then
  echo "$remote" > "$STATE/last-sha"
  rm -f "$STATE/last-failed-sha"
  log "DEPLOYED $remote backup=$backup"
  exit 0
fi

# Health check failed: put back exactly what this release touched.
log "health check failed, rolling back from $backup"
if [ -n "$backup" ] && [ -d "$backup/site" ]; then
  python3 - "$REL/release.json" "$backup" <<'PY' || log "ROLLBACK COPY FAILED, restore by hand from $backup"
import json, shutil, sys
from pathlib import Path
site = Path('/var/www/montessori-ksa'); backup = Path(sys.argv[2])
for name in json.load(open(sys.argv[1]))['files']:
    old = backup / 'site' / name
    if old.exists(): shutil.copy2(old, site / name)
    elif (site / name).exists(): (site / name).unlink()
for f, dst in (('montessori-ksa', '/etc/nginx/sites-enabled/montessori-ksa'),
               ('mk-csp-parts.conf', '/etc/nginx/snippets/mk-csp-parts.conf'),
               ('mk-headers.conf', '/etc/nginx/snippets/mk-headers.conf')):
    shutil.copy2(backup / f, dst)
orig = backup / 'montessori-ksa.orig'
if orig.exists(): shutil.copy2(orig, '/etc/nginx/sites-enabled/montessori-ksa.orig')
PY
  nginx -t && systemctl reload nginx && log "rolled back" || log "ROLLBACK nginx reload FAILED, check by hand"
fi
fail "health check"
