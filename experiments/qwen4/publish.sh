#!/bin/zsh
# Copies the engine to its own public repository (github.com/sciencemj/qwen4-on-ssd):   ./publish.sh <that checkout>
# The code is written here; what differs there is only the names. Look at the difference there, test, then commit.
set -e
cd "$(dirname "$0")/../.."
to=${1:?folder of the qwen4-on-ssd checkout}
put() {
  sed -E -e 's/from argos import qwen4_engine, qwen4_pack/from qwen4_on_ssd import engine as qwen4_engine  # noqa: E402\
from qwen4_on_ssd import pack as qwen4_pack/' \
    -e 's/argos\.qwen4_/qwen4_on_ssd./g' -e 's/qwen4_(model|engine|pack)\.py/\1.py/g' $1 > $to/$2
}
for part in model engine pack; do put backend/src/argos/qwen4_$part.py src/qwen4_on_ssd/$part.py; done
put backend/tests/test_qwen4.py tests/test_engine.py
for tool in check bench; do put experiments/qwen4/$tool.py tools/$tool.py; done
cp experiments/qwen4/reference.json $to/tools/
