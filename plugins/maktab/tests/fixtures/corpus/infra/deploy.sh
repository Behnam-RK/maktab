#!/bin/bash
# ====================
set -euo pipefail
echo "a # not a comment"  # prints a line
x=${#HOME} # shellcheck disable=SC2034
curl https://example.com/#anchor
