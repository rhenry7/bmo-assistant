#!/bin/bash
# Turns one L2-ARCTIC speaker into a Piper training set (on the Mac, before
# renting a GPU): 22,050 Hz mono WAVs plus metadata.csv ("file.wav|text").
#
#   ./training/prepare_l2arctic.sh ~/Downloads/l2arctic_release_v5.0 YDCK
#   ./training/prepare_l2arctic.sh ~/Downloads/l2arctic_release_v5.0 --preview
#
# --preview makes a short listen of each Korean woman (HJK, YDCK) to choose from.
# Output: training/dataset/<SPEAKER>/ and training/dataset/<SPEAKER>.tar.gz (to upload).
set -euo pipefail
cd "$(dirname "$0")"
SRC=${1:?"path to the extracted L2-ARCTIC folder"}
WHAT=${2:-YDCK}
command -v sox >/dev/null || { echo "Needs sox: brew install sox"; exit 1; }

speaker_dir() {
  # The release ships one zip per speaker (YDCK.zip); unpack it the first time.
  local spk=$1
  if [ ! -d "$SRC/$spk" ] && [ -f "$SRC/$spk.zip" ]; then
    unzip -q "$SRC/$spk.zip" -d "$SRC"
  fi
  [ -d "$SRC/$spk/wav" ] || { echo "No $SRC/$spk/wav (is this the L2-ARCTIC folder?)"; exit 1; }
  echo "$SRC/$spk"
}

if [ "$WHAT" = "--preview" ]; then
  mkdir -p preview
  for spk in HJK YDCK; do
    d=$(speaker_dir $spk)
    files=$(ls "$d"/wav/*.wav | head -n 6)
    # shellcheck disable=SC2086
    sox $files preview/$spk.wav rate 22050 channels 1
    echo "preview/$spk.wav"
  done
  echo "Listen: afplay training/preview/HJK.wav; afplay training/preview/YDCK.wav"
  exit 0
fi

SPK=$WHAT
d=$(speaker_dir "$SPK")
OUT=dataset/$SPK
mkdir -p "$OUT/wavs"
: > "$OUT/metadata.csv"
n=0; skipped=0
for wav in "$d"/wav/*.wav; do
  id=$(basename "$wav" .wav)
  txt="$d/transcript/$id.txt"
  if [ ! -s "$txt" ]; then skipped=$((skipped + 1)); continue; fi
  text=$(tr -s '\r\n\t' '   ' < "$txt" | sed 's/^ *//; s/ *$//; s/|/ /g')
  # Trim long silences at the ends, mono, 22,050 Hz, 16-bit.
  sox "$wav" -b 16 "$OUT/wavs/$id.wav" channels 1 rate 22050 \
    silence 1 0.05 0.5% reverse silence 1 0.05 0.5% reverse pad 0.1 0.2
  echo "$id.wav|$text" >> "$OUT/metadata.csv"
  n=$((n + 1))
done
secs=$(for f in "$OUT"/wavs/*.wav; do soxi -D "$f"; done | awk '{s+=$1} END {printf "%.0f", s}')
tar -czf "dataset/$SPK.tar.gz" -C dataset "$SPK"
echo "$SPK: $n clips, $((secs / 60)) min of audio (skipped $skipped without a transcript)"
echo "Upload dataset/$SPK.tar.gz to the GPU machine, then run training/train_on_gpu.sh there."
