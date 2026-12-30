#!/usr/bin/env bash
# Compare the image with the checksums in an already verified source archive,
# not a second copy of the workspace or a manifest supplied by the image.
set -euo pipefail
[[ $# == 2 ]] || { echo 'Usage: check_image_payload.sh LOCAL_IMAGE VERIFIED_ARCHIVE' >&2; exit 2; }
image=$1
archive=$2
id=$(docker image inspect --format '{{.Id}}' -- "$image")
[[ $id =~ ^sha256:[a-f0-9]{64}$ ]]
# Only the paths copied into /app by the runtime Dockerfile belong here.
# Refuse an empty selection. The CLI must also fail on any missing/mismatched file.
tar -xzOf "$archive" basswiesn-release/SHA256SUMS |
  LC_ALL=C grep -E '^[0-9a-f]{64}  (basswiesn/|tools/|docs/|requirements\.(txt|lock)$|FEATURES\.md$|RELEASE_CHECKLIST\.md$)' |
  docker run --rm -i --network none --read-only --cap-drop ALL \
    --security-opt no-new-privileges:true --entrypoint sha256sum "$id" -c - |
  awk '/: OK$/ {n++; next} {print > "/dev/stderr"; bad=1}
       END {if (!n || bad) exit 1; print "Matching release payload files:", n}'
