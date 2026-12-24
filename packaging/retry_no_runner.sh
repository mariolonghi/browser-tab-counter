#!/bin/bash
# Re-run a workflow run's unfinished jobs, but only if GitHub never gave one of
# them a machine and nothing really failed. DRY=1 only says what it would do.
#   ./packaging/retry_no_runner.sh <run id>
set -euo pipefail
REPO="${GITHUB_REPOSITORY:-mariolonghi/browser-tab-counter}"
starved=0
while IFS=$'\t' read -r job name conclusion; do
    [[ -n "$job" ]] || continue
    if gh api "repos/$REPO/check-runs/$job/annotations" --jq '.[].message' \
            | grep "not acquired by Runner" >/dev/null; then
        echo "no machine for: $name"
        starved=1
    elif [[ "$conclusion" != cancelled ]]; then
        echo "really failed: $name; not retrying"
        exit 0
    fi
done < <(gh api "repos/$REPO/actions/runs/$1/jobs?per_page=100" --jq '.jobs[]
    | select(.conclusion == "failure" or .conclusion == "cancelled" or .conclusion == "timed_out")
    | [.id, .name, .conclusion] | @tsv')
if [[ $starved == 0 ]]; then echo "nothing to retry"; exit 0; fi
echo "re-running"
[[ -n "${DRY:-}" ]] || gh run rerun "$1" --failed --repo "$REPO"
