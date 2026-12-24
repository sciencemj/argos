#!/bin/zsh
# Runs one of these scripts in the backend's environment:   QWEN4_MODEL=<folder> ./run.sh check.py
# One model at a time on this Mac: the lock the other model runs use.
# The file inside keeps another script's clean-up (a bare rmdir) from taking the lock away mid-run:
# on 2026-12-24 that put two 7 GB runs in memory at once and filled 13 GB of swap.
cd "$(dirname "$0")"
L=/tmp/argos-model.lock
until mkdir $L 2>/dev/null; do sleep 0.02; done
touch $L/argos-qwen4
trap 'rm $L/argos-qwen4 2>/dev/null && rmdir $L' EXIT
trap 'exit 1' INT TERM
echo "lock $(date +%T)"
uv run --project ../../backend python "$@"
