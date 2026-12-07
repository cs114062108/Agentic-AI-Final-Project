# For git checking
# run 'bash git_check.sh' in git bash

set -eux

git fetch origin
git status
git log HEAD..origin/main --oneline
git diff --stat HEAD..origin/main
