#!/bin/bash
# Fine-tunes a Piper voice on one L2-ARCTIC speaker, on a rented Linux GPU
# machine (e.g. a RunPod / vast.ai PyTorch + CUDA image, RTX 3090 or better).
# Then exports BMO's voice: out/en_US-bmo_ko-medium.onnx (+ .onnx.json).
#
#   SPEAKER=YDCK bash train_on_gpu.sh            # dataset/YDCK.tar.gz next to this script
#   EPOCHS=1000 SPEAKER=YDCK bash train_on_gpu.sh  # quicker, a little rougher
#
# Safe to re-run: it resumes from the last checkpoint if training stopped.
set -euo pipefail
cd "$(dirname "$0")"
SPEAKER=${SPEAKER:-YDCK}
EPOCHS=${EPOCHS:-2000}           # Piper's recipe for voices made from ~1-4 h of audio
BATCH=${BATCH:-32}
NAME=${NAME:-en_US-bmo_ko-medium}
PIPER_TAG=v1.8.0
BASE_URL="https://huggingface.co/datasets/rhasspy/piper-checkpoints/resolve/main/en/en_US/lessac/medium"
BASE_CKPT="epoch=2164-step=1355540.ckpt"
WORK=$PWD/work

echo "=== $(date) training $NAME from $SPEAKER, $EPOCHS epochs ==="
nvidia-smi --query-gpu=name,memory.total --format=csv || { echo "No NVIDIA GPU found."; exit 1; }

# 1. Piper's training code (pinned), as its docs describe.
if [ ! -d piper1-gpl ]; then
  (sudo apt-get update && sudo apt-get install -y build-essential cmake ninja-build) 2>/dev/null \
    || (apt-get update && apt-get install -y build-essential cmake ninja-build)
  git clone --depth 1 --branch "$PIPER_TAG" https://github.com/OHF-voice/piper1-gpl.git
  python3 -m venv piper1-gpl/.venv
  piper1-gpl/.venv/bin/pip install --upgrade pip
  (cd piper1-gpl && .venv/bin/pip install -e '.[train]' && ./build_monotonic_align.sh \
    && .venv/bin/python setup.py build_ext --inplace)
fi
PY=$PWD/piper1-gpl/.venv/bin/python

# 2. The dataset (from prepare_l2arctic.sh) and the voice we start from.
mkdir -p "$WORK" out
[ -d "$WORK/$SPEAKER" ] || tar -xzf "dataset/$SPEAKER.tar.gz" -C "$WORK"
[ -s "$WORK/$BASE_CKPT" ] || curl -fL --retry 3 -o "$WORK/$BASE_CKPT" "$BASE_URL/$BASE_CKPT"

# 3. Train. Resume if a previous run left a checkpoint; otherwise start from Lessac's weights.
RUNS=$WORK/runs
LAST=$(ls -t "$RUNS"/lightning_logs/version_*/checkpoints/last.ckpt 2>/dev/null | head -n 1 || true)
if [ -n "$LAST" ]; then START=(--ckpt_path "$LAST"); echo "Resuming from $LAST"
else START=(--model.warmstart_ckpt "$WORK/$BASE_CKPT"); fi

"$PY" -m piper.train fit \
  --data.voice_name "$NAME" \
  --data.csv_path "$WORK/$SPEAKER/metadata.csv" \
  --data.audio_dir "$WORK/$SPEAKER/wavs" \
  --model.sample_rate 22050 \
  --data.espeak_voice en-us \
  --data.cache_dir "$WORK/cache" \
  --data.config_path "out/$NAME.onnx.json" \
  --data.batch_size "$BATCH" \
  --trainer.max_epochs "$EPOCHS" \
  --trainer.default_root_dir "$RUNS" \
  "${START[@]}"

# 4. Export the latest checkpoint (Piper's docs: usually as good as the best one).
FINAL=$(ls -t "$RUNS"/lightning_logs/version_*/checkpoints/last.ckpt | head -n 1)
"$PY" -m piper.train.export_onnx --checkpoint "$FINAL" --output-file "out/$NAME.onnx"

# 5. A few lines to listen to before downloading.
for line in "Hi! I'm BMO. Do you want to play a video game?" \
            "It's forty-three degrees and clear. No rain expected today." \
            "The next G train to Court Square is in five minutes."; do
  echo "$line"
done | "$PY" -m piper -m "out/$NAME.onnx" -d out/samples 2>/dev/null || true
ls -la out out/samples 2>/dev/null || true
echo "=== done $(date): download out/$NAME.onnx and out/$NAME.onnx.json ==="
