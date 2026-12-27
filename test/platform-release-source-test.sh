#!/usr/bin/env bash
set -euo pipefail

guard="$(cd "$(dirname "$0")/.." && pwd)/deploy/platform-release-source.sh"
sandbox="$(mktemp -d)"
trap 'rm -rf "$sandbox"' EXIT
mkdir "$sandbox/home" "$sandbox/hooks"
export HOME="$sandbox/home" GIT_CONFIG_NOSYSTEM=1 GIT_CONFIG_GLOBAL=/dev/null GIT_ALLOW_PROTOCOL=file
unset GIT_DIR GIT_WORK_TREE GIT_INDEX_FILE GIT_CONFIG_COUNT GIT_CONFIG_PARAMETERS
cd "$sandbox"
git init --quiet --bare -b main origin.git
git --git-dir=origin.git config core.hooksPath "$sandbox/hooks"
git init --quiet -b main work
cd work
git config core.hooksPath "$sandbox/hooks"
git config user.name "Release Test"
git config user.email "release@example.com"
git remote add origin "$sandbox/origin.git"
git commit --quiet --allow-empty -m first
git push -q origin main
main="$(git rev-parse HEAD)"
export GITHUB_OUTPUT="$sandbox/outputs"
export GITHUB_EVENT_NAME=push RELEASE_TAG=v1.2.3
export GITHUB_REF="refs/tags/$RELEASE_TAG" GITHUB_SHA="$main"
git tag -a "$RELEASE_TAG" -m release
git push -q origin "$GITHUB_REF"

reject() {
  if bash "$guard" "$1" >"$sandbox/error" 2>&1; then
    echo "Unexpectedly allowed $1 for $GITHUB_REF" >&2
    exit 1
  fi
  grep -Fq "Platform release $2" "$sandbox/error" || { cat "$sandbox/error" >&2; exit 1; }
}

bash "$guard" prepare
grep -Fxq "commit_sha=$main" "$GITHUB_OUTPUT"
grep -Fxq 'tag_exists=true' "$GITHUB_OUTPUT"
GITHUB_SHA="$(git rev-parse "$GITHUB_REF")" bash "$guard" publish
git tag v1.2.2
git push -q origin refs/tags/v1.2.2
RELEASE_TAG=v1.2.2 GITHUB_REF=refs/tags/v1.2.2 bash "$guard" publish
GITHUB_REF=refs/tags/v1.2.2 reject prepare "requires the pushed tag"

git switch --quiet -c unmerged
git commit --quiet --allow-empty -m unmerged
GITHUB_SHA="$(git rev-parse HEAD)"
RELEASE_TAG=v1.2.4
export GITHUB_REF="refs/tags/$RELEASE_TAG"
git tag "$RELEASE_TAG"
git push -q origin "$GITHUB_REF"
reject prepare "requires the current origin/main commit"

git switch --quiet main
export GITHUB_EVENT_NAME=workflow_dispatch GITHUB_REF=refs/heads/main GITHUB_SHA="$main"
# An existing tag on another branch must never select the release source.
reject prepare "tag must point to the verified commit"
RELEASE_TAG=v1.2.3 bash "$guard" prepare
export RELEASE_TAG=v1.2.5-rc.1
GITHUB_REF=refs/heads/feature reject prepare "must be dispatched from main"
: > "$GITHUB_OUTPUT"
bash "$guard" prepare
grep -Fxq 'tag_exists=false' "$GITHUB_OUTPUT"
grep -Fxq "commit_sha=$main" "$GITHUB_OUTPUT"
TAG_EXISTED=false bash "$guard" ensure
git ls-remote origin "refs/tags/$RELEASE_TAG^{}" | grep -q "^$main"
bash "$guard" publish

# A tag can move or disappear during verification. Never recreate a previously seen tag.
git push -q origin ":refs/tags/$RELEASE_TAG"
TAG_EXISTED=true reject ensure "tag disappeared during verification"
reject publish "requires the verified tag"
GITHUB_EVENT_NAME=push GITHUB_REF="refs/tags/$RELEASE_TAG" reject prepare "pushed tag is missing"
git push -q origin "unmerged:refs/tags/$RELEASE_TAG"
reject ensure "tag must point to the verified commit"
reject publish "tag must point to the verified commit"
RELEASE_TAG=v0.2.0-cli.1 reject prepare "workflow must not publish CLI bridge tag"
RELEASE_TAG=ae-cli/v1.2.3 reject prepare "requires a valid platform tag"
RELEASE_TAG=$'v1.2.3\ninjected=true' reject prepare "requires a valid platform tag"
GITHUB_SHA="$(git rev-parse unmerged)" reject prepare "checkout differs from the event"

# Read the remote, even if the runner still has a valid local tag and stale origin/main.
export RELEASE_TAG=v1.2.3
git --git-dir="$sandbox/origin.git" update-ref refs/heads/main "$(git rev-parse unmerged)"
reject publish "requires the current origin/main commit"
export RELEASE_TAG=v1.3.0
TAG_EXISTED=false reject ensure "requires the current origin/main commit"
test -z "$(git ls-remote origin "refs/tags/$RELEASE_TAG")"
