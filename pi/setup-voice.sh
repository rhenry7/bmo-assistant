#!/bin/bash
# Installs BMO's ears and voice on the Pi (needs internet, once): builds
# whisper.cpp's whisper-cli, downloads the tiny English speech model, and
# Piper (text to speech) with BMO's voice, into /opt/bmo-voice. Takes 10-20 minutes on a Pi 4. Runs by itself on the first
# boot with internet (bmo-voice-setup.service) and logs to
# /boot/transit-display/voice-setup-log.txt; safe to run again by hand:
#   sudo bash /boot/transit-display/pi/setup-voice.sh
set -euo pipefail
DIR=${BMO_VOICE_DIR:-/opt/bmo-voice}
WHISPER_TAG=v1.8.6
MODEL=ggml-tiny.en.bin
MODEL_URL=https://huggingface.co/ggerganov/whisper.cpp/resolve/main/$MODEL
CLI=$DIR/whisper.cpp/build/bin/whisper-cli
PIPER_URL=https://github.com/rhasspy/piper/releases/download/2023.11.14-2/piper_linux_aarch64.tar.gz
VOICE=en_GB-semaine-medium   # BMO's voice: Poppy (speaker 3), young, British, cheerful
VOICE_URL=https://huggingface.co/rhasspy/piper-voices/resolve/main/en/en_GB/semaine/medium/$VOICE

echo "=== BMO voice setup $(date) ==="
if [ -x "$CLI" ] && [ -s "$DIR/models/$MODEL" ] && [ -x "$DIR/piper/piper" ] && [ -s "$DIR/models/$VOICE.onnx" ]; then
  echo "Already installed."
  touch "$DIR/.done"
  exit 0
fi

# Wait for the internet (Wi-Fi can take a while at boot).
for _ in $(seq 1 30); do
  curl -sf --max-time 10 -o /dev/null https://github.com && break
  echo "Waiting for internet..."; sleep 10
done

apt-get update
apt-get install -y build-essential cmake git curl alsa-utils

mkdir -p "$DIR/models"
if [ ! -x "$CLI" ]; then
  rm -rf "$DIR/whisper.cpp"
  git clone --depth 1 --branch "$WHISPER_TAG" https://github.com/ggml-org/whisper.cpp "$DIR/whisper.cpp"
  cd "$DIR/whisper.cpp"
  cmake -B build -DCMAKE_BUILD_TYPE=Release -DBUILD_SHARED_LIBS=OFF \
    -DWHISPER_BUILD_TESTS=OFF -DWHISPER_BUILD_EXAMPLES=ON
  cmake --build build -j 4 --config Release --target whisper-cli
fi

if [ ! -s "$DIR/models/$MODEL" ]; then
  curl -fL --retry 3 -o "$DIR/models/$MODEL.part" "$MODEL_URL"
  mv "$DIR/models/$MODEL.part" "$DIR/models/$MODEL"
fi

# BMO's voice: Piper's ready-made Pi build, and the voice it speaks with.
if [ ! -x "$DIR/piper/piper" ]; then
  curl -fL --retry 3 -o /tmp/piper.tgz "$PIPER_URL"
  tar -xzf /tmp/piper.tgz -C "$DIR"
  rm -f /tmp/piper.tgz
fi
for ext in onnx onnx.json; do
  if [ ! -s "$DIR/models/$VOICE.$ext" ]; then
    curl -fL --retry 3 -o "$DIR/models/$VOICE.$ext.part" "$VOICE_URL.$ext"
    mv "$DIR/models/$VOICE.$ext.part" "$DIR/models/$VOICE.$ext"
  fi
done

echo "--- check ---"
"$CLI" --help >/dev/null && echo "whisper-cli: ok"
echo "Hi, I'm BMO." | "$DIR/piper/piper" --model "$DIR/models/$VOICE.onnx" --output_file /tmp/bmo-test.wav \
  && echo "piper: ok ($(stat -c %s /tmp/bmo-test.wav) bytes)"
ls -la "$DIR/models"
echo "Sound cards (the USB mic should be listed):"
arecord -l || true

touch "$DIR/.done"
# Restart the board so it starts listening.
systemctl restart transit-display.service || true
echo "=== done $(date) ==="
