#!/usr/bin/env bash
set -euo pipefail

echo "Running '$0' $(date)"
DOTFILES_MINIMAL=1 make
