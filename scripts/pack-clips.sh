#!/bin/bash
# Zips scripts/cut-clips.py's clips for Colab (wake-model/colab.sh real):
# wake-model/corpus/real.zip with positive/ and negative/. Listen to
# clips/check/ first: move any real single "Hey BMO" into positive/.
set -euo pipefail
cd "$(dirname "$0")/../wake-model/corpus/clips"
rm -f ../real.zip
zip -q -r ../real.zip positive negative
echo "wake-model/corpus/real.zip: $(ls positive | wc -l | tr -d ' ') \"Hey BMO\" clips, $(ls negative | wc -l | tr -d ' ') talk pieces"
