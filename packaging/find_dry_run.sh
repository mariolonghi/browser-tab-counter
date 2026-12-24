#!/bin/bash
# Print "run=<id>" for a passed dry run ("Run workflow") of release.yml at exactly
# this commit whose DMG can still be downloaded, or "run=" when there is none.
#   ./packaging/find_dry_run.sh <commit sha>
set -euo pipefail
REPO="${GITHUB_REPOSITORY:-mariolonghi/browser-tab-counter}"
for run in $(gh api "repos/$REPO/actions/workflows/release.yml/runs?head_sha=$1&event=workflow_dispatch&status=success" \
        --jq '.workflow_runs[].id'); do
    kept="$(gh api "repos/$REPO/actions/runs/$run/artifacts" \
        --jq '[.artifacts[] | select(.name == "BrowserTabCounter-dmg" and (.expired | not))] | length')"
    if [[ "$kept" != 0 ]]; then
        echo "publishing the DMG proven by run $run" >&2
        echo "run=$run"
        exit 0
    fi
done
echo "no dry run of this commit; building" >&2
echo "run="
