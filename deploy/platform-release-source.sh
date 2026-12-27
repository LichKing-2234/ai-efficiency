#!/usr/bin/env bash
set -euo pipefail

fail() {
  echo "Platform release $*" >&2
  exit 1
}

tag_ref="refs/tags/$RELEASE_TAG"
[[ "$RELEASE_TAG" =~ ^v[0-9]+\.[0-9]+\.[0-9]+([-.][0-9A-Za-z.-]+)?$ ]] || fail "requires a valid platform tag"
git check-ref-format "$tag_ref" || fail "requires a valid tag ref"
[[ "$RELEASE_TAG" != *-cli.* ]] || fail "workflow must not publish CLI bridge tag $RELEASE_TAG"

case "$GITHUB_EVENT_NAME" in
  push) [[ "$GITHUB_REF" == "$tag_ref" ]] || fail "requires the pushed tag" ;;
  workflow_dispatch) [[ "$GITHUB_REF" == refs/heads/main ]] || fail "must be dispatched from main" ;;
  *) fail "does not support this event" ;;
esac
commit="$(git rev-parse --verify 'HEAD^{commit}')"
[[ "$commit" == "$(git rev-parse --verify "$GITHUB_SHA^{commit}")" ]] || fail "checkout differs from the event"

# Read both refs from the same remote advertisement. Annotated tags have a peeled entry.
refs="$(git ls-remote --exit-code origin refs/heads/main "$tag_ref" "$tag_ref^{}")"
main=''
tag=''
peeled=''
while read -r sha ref; do
  case "$ref" in
    refs/heads/main) main=$sha ;;
    "$tag_ref") tag=$sha ;;
    "$tag_ref^{}") peeled=$sha ;;
  esac
done <<< "$refs"
[[ "$commit" == "$main" ]] || fail "requires the current origin/main commit"

tag_exists=false
if [[ -n "$tag" ]]; then
  [[ "${peeled:-$tag}" == "$commit" ]] || fail "tag must point to the verified commit"
  tag_exists=true
elif [[ "$GITHUB_EVENT_NAME" != workflow_dispatch ]]; then
  fail "pushed tag is missing"
fi

case "$1" in
  prepare)
    echo "commit_sha=$commit" >> "$GITHUB_OUTPUT"
    echo "tag_exists=$tag_exists" >> "$GITHUB_OUTPUT"
    ;;
  ensure)
    if [[ "$tag_exists" == false ]]; then
      [[ "$TAG_EXISTED" == false ]] || fail "tag disappeared during verification"
      git -c user.name="github-actions[bot]" -c user.email="41898282+github-actions[bot]@users.noreply.github.com" \
        tag -a "$RELEASE_TAG" "$commit" -m "Release $RELEASE_TAG"
      git push --quiet origin "$tag_ref:$tag_ref"
    fi
    ;;
  publish)
    [[ "$tag_exists" == true ]] || fail "requires the verified tag"
    ;;
  *) fail "requires prepare, ensure or publish" ;;
esac
