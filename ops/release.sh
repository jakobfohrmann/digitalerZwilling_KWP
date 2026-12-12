#!/bin/sh
# Bringt den Stand, der gerade auf Staging läuft, in die Produktion.
#
#   ops/release.sh            nächste Patch-Version (v1.2.3 -> v1.2.4)
#   ops/release.sh 1.3.0      genau diese Version
#
# Taggt den aktuellen master auf GitLab (git.tarulo.de). Die Tag-Pipeline baut
# nicht neu: Sie gibt dem Image, das Staging schon fährt (Tag = Commit-Hash),
# den Versionsnamen und spielt es auf Produktion.
set -eu

# Der GitLab-Remote, unabhängig davon, wie er lokal heißt (origin ist GitHub).
REMOTE=$(git remote -v | awk '/git\.tarulo\.de/ && /\(push\)/ { print $1; exit }')
[ -n "$REMOTE" ] || { echo "kein Remote auf git.tarulo.de gefunden" >&2; exit 1; }

git fetch --quiet --tags "$REMOTE" master
HEAD=$(git rev-parse "$REMOTE/master")

if [ $# -gt 0 ]; then
  VERSION=v${1#v}
else
  LAST=$(git tag --list 'v*' --sort=-v:refname | head -n1)
  if [ -z "$LAST" ]; then
    VERSION=v1.0.0
  else
    VERSION=$(echo "$LAST" | awk -F. '{ printf "%s.%s.%d", $1, $2, $3 + 1 }')
  fi
fi

echo "$VERSION" | grep -qE '^v[0-9]+\.[0-9]+\.[0-9]+$' || { echo "keine Version: $VERSION" >&2; exit 1; }
git rev-parse -q --verify "refs/tags/$VERSION" >/dev/null && { echo "$VERSION gibt es schon" >&2; exit 1; }

LAST=$(git describe --tags --abbrev=0 --match 'v*' "$HEAD" 2>/dev/null || true)
echo "Release $VERSION = $REMOTE/master $(git log -1 --format='%h %s' "$HEAD")"
echo "Achtung: Wurde zuletzt ein MR-Branch per staging:review auf Staging gespielt,"
echo "zeigt Staging gerade nicht master. Im Zweifel vorher die master-Pipeline neu starten."
echo
git log --format='  %h %s' ${LAST:+$LAST..}"$HEAD"
echo
printf 'Live gehen? [j/N] '
read -r ok
[ "$ok" = "j" ] || [ "$ok" = "J" ] || { echo "abgebrochen"; exit 1; }

git tag -a "$VERSION" "$HEAD" -m "Release $VERSION"
git push --quiet "$REMOTE" "$VERSION"
echo "$VERSION gepusht, die Pipeline bringt es live:"
echo "  https://git.tarulo.de/jaki/digitalerZwilling_KWP/-/pipelines?scope=tags"
