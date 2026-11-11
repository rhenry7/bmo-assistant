#!/bin/bash
# Bundles the Python packages the board needs (pure Python, works on any Pi
# without internet) into vendor/.
set -euo pipefail
cd "$(dirname "$0")/.."
rm -rf vendor
python3 -m pip install --target vendor --python-version 3.9 --platform any \
  --implementation py --only-binary=:all: gtfs-realtime-bindings "protobuf<5"
echo "vendor/ ready"
