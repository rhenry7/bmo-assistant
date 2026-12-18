#!/bin/bash
# Installs BMO's ears and voice on the Pi (needs internet, once): builds
# whisper.cpp's whisper-cli, downloads the tiny English speech model, and
# Piper (text to speech) with BMO's voice, into /opt/bmo-voice. Takes 10-20 minutes on a Pi 4. Runs by itself on the first
# boot with internet (bmo-voice-setup.service) and logs to
# /var/log/bmo-voice-setup.log (copied to the card as voice-setup-log.txt
# every 2 minutes); safe to run again by hand:
#   sudo bash /boot/transit-display/pi/setup-voice.sh
set -euo pipefail
DIR=${BMO_VOICE_DIR:-/opt/bmo-voice}
WHISPER_TAG=v1.8.6
MODEL=ggml-tiny.en.bin
MODEL_URL=https://huggingface.co/ggerganov/whisper.cpp/resolve/main/$MODEL
# The same model, compressed (8-bit): smaller and often faster on a Pi. The
# speed test below picks whichever is faster and writes it to whisper-model.
FAST_MODEL=ggml-tiny.en-q8_0.bin
FAST_MODEL_URL=https://huggingface.co/ggerganov/whisper.cpp/resolve/main/$FAST_MODEL
CLI=$DIR/whisper.cpp/build/bin/whisper-cli
# Piper's ready-made build for this Pi's programs: 32-bit (armhf) or 64-bit
# (arm64). Not `uname -m`: a Pi 4 runs a 64-bit kernel under 32-bit Pi OS.
case "$(dpkg --print-architecture 2>/dev/null || uname -m)" in
  arm64|aarch64) PIPER_ARCH=aarch64 ;;
  armhf|armel|armv7l|armv6l) PIPER_ARCH=armv7l ;;
  amd64|x86_64) PIPER_ARCH=x86_64 ;;
  *) echo "Unknown system $(dpkg --print-architecture 2>/dev/null) / $(uname -m)"; exit 1 ;;
esac
echo "Piper build: $PIPER_ARCH"
PIPER_URL=https://github.com/rhasspy/piper/releases/download/2023.11.14-2/piper_linux_$PIPER_ARCH.tar.gz
# The 2023.11 armv7 build can crash ("... is not a single codepoint"): then
# the older release is tried, and then espeak-ng, so BMO always has a voice.
PIPER_OLD_URL=https://github.com/rhasspy/piper/releases/download/v1.2.0/piper_armv7.tar.gz
[ "$PIPER_ARCH" = aarch64 ] && PIPER_OLD_URL=https://github.com/rhasspy/piper/releases/download/v1.2.0/piper_arm64.tar.gz
[ "$PIPER_ARCH" = x86_64 ] && PIPER_OLD_URL=https://github.com/rhasspy/piper/releases/download/v1.2.0/piper_amd64.tar.gz
VOICE=en_GB-semaine-medium   # BMO's voice: Poppy (speaker 3), young, British, cheerful
# Pinned to the version before 2026-12-05: semaine was then retrained for
# Piper 1.5, whose phonemes ("aɪ") the ready-made Piper builds can't read.
VOICE_REV=0e65c26a78e9a841beb05f417d0240aca74d38cb
VOICE_URL=https://huggingface.co/rhasspy/piper-voices/resolve/$VOICE_REV/en/en_GB/semaine/medium/$VOICE

echo "=== BMO voice setup $(date) ==="
# BMO speaks through $DIR/bmo-tts: Piper, or espeak-ng if no Piper works here.
# It takes Piper's flags. tts_ok: does it really make speech?
tts_ok() {
  rm -f /tmp/bmo-test.wav
  echo "Hi, I'm BMO." | "$DIR/bmo-tts" --model "$DIR/models/$VOICE.onnx" --output_file /tmp/bmo-test.wav \
    --length_scale 1.0 --speaker 3 >/tmp/bmo-tts.err 2>&1 \
    && [ "$(stat -c %s /tmp/bmo-test.wav 2>/dev/null || echo 0)" -gt 10000 ]
}
use_piper() {  # [path to a piper binary]
  printf '#!/bin/sh\n# BMO speaks with Piper (written by setup-voice.sh)\nexec "%s" "$@"\n' "$1" > "$DIR/bmo-tts"
  chmod +x "$DIR/bmo-tts"
}
use_espeak() {
  cat > "$DIR/bmo-tts" <<'TTS'
#!/bin/bash
# BMO speaks with espeak-ng (no Piper build worked on this Pi). Takes Piper's
# flags: --output_file, --length_scale; the others are ignored.
out=/dev/stdout; speed=165
while [ $# -gt 0 ]; do
  case "$1" in
    --output_file) out=$2; shift 2 ;;
    --length_scale) speed=$(awk -v s="$2" 'BEGIN { printf "%d", 165 / (s > 0 ? s : 1) }'); shift 2 ;;
    *) shift ;;
  esac
done
exec espeak-ng -v en-gb+f3 -s "$speed" -p 70 -w "$out" --stdin
TTS
  chmod +x "$DIR/bmo-tts"
}
# Done only with the fast whisper build (32-bit) and Piper, not espeak-ng
# (unless no Piper worked last time: .piper-failed).
fast_ok() { [ "$PIPER_ARCH" != armv7l ] || [ -f "$DIR/.whisper-neon-tried" ]; }
voice_ok() { grep -q "with Piper" "$DIR/bmo-tts" 2>/dev/null || [ -f "$DIR/.piper-failed-v5" ]; }
# BMO's "Hey BMO" model (server/wakeword.py) runs on numpy and onnxruntime,
# which Pi OS's Python lacks: they go in $DIR/wake-py. Without them (no
# internet yet, or 32-bit Pi OS: no onnxruntime build) BMO listens for
# "Hey BMO" in whisper's text instead, as before.
wake_ok() { PYTHONPATH="$DIR/wake-py" python3 -c "import numpy, onnxruntime" 2>/dev/null; }
install_wake() {
  wake_ok && { echo "wake model: numpy and onnxruntime ok"; return 0; }
  python3 -m pip --version >/dev/null 2>&1 || apt-get install -y python3-pip || return 1
  rm -rf "$DIR/wake-py.new"
  python3 -m pip install --quiet --no-cache-dir --target "$DIR/wake-py.new" numpy onnxruntime \
    && rm -rf "$DIR/wake-py" && mv "$DIR/wake-py.new" "$DIR/wake-py" && wake_ok \
    && echo "wake model: installed numpy and onnxruntime"
}
if [ -x "$CLI" ] && [ -s "$DIR/models/$MODEL" ] && [ -s "$DIR/whisper-model" ] && [ -x "$DIR/bmo-tts" ] && fast_ok && voice_ok && tts_ok; then
  echo "Already installed ($(sed -n 2p "$DIR/bmo-tts"))."
  install_wake || echo "wake model: not installed (BMO wakes on whisper's text)"
  touch "$DIR/.done" "$DIR/.done-v6"
  systemctl restart transit-display.service || true
  exit 0
fi

# Wait for the internet (Wi-Fi can take a while at boot).
for _ in $(seq 1 30); do
  curl -sf --max-time 10 -o /dev/null https://github.com && break
  echo "Waiting for internet..."; sleep 10
done

# The Pi has no clock battery: until it sets its clock from the internet,
# downloads are refused as "not valid yet". Wait for that (up to 10 minutes).
for _ in $(seq 1 60); do
  [ "$(timedatectl show -p NTPSynchronized --value 2>/dev/null)" = "yes" ] && break
  echo "Waiting for the clock to be set..."; sleep 10
done
date

# The desktop's own updater can be holding apt at boot: keep trying.
for i in $(seq 1 20); do
  apt-get update && break
  echo "apt-get update failed (try $i); trying again in 30 s"; sleep 30
done
for i in $(seq 1 20); do
  apt-get install -y build-essential cmake git curl alsa-utils espeak-ng unclutter && break
  echo "apt-get install failed (try $i); trying again in 30 s"; sleep 30
done

mkdir -p "$DIR/models"
if [ ! -x "$CLI" ]; then
  # Keep an earlier download and build (it takes ~20 minutes on a Pi 4):
  # only what's missing is built again.
  # A download cut short (the Pi restarted mid-clone, 2026-12-08) leaves
  # broken files that fail every build: keep a copy only if git says it's
  # complete and unchanged, and download into a side folder first.
  src_ok() {
    grep -q '^project(' "$DIR/whisper.cpp/CMakeLists.txt" 2>/dev/null \
      && git -C "$DIR/whisper.cpp" diff --quiet HEAD 2>/dev/null
  }
  if ! src_ok; then
    echo "Downloading whisper.cpp $WHISPER_TAG..."
    rm -rf "$DIR/whisper.cpp" "$DIR/whisper.cpp.part"
    git clone --depth 1 --branch "$WHISPER_TAG" https://github.com/ggml-org/whisper.cpp "$DIR/whisper.cpp.part"
    mv "$DIR/whisper.cpp.part" "$DIR/whisper.cpp"
  fi
  cd "$DIR/whisper.cpp"
  # 32-bit Pi OS: 64-bit atomics live in libatomic, which isn't linked by
  # default ("undefined reference to __atomic_load_8").
  configure() {
    cmake -B build -DCMAKE_BUILD_TYPE=Release -DBUILD_SHARED_LIBS=OFF \
      -DWHISPER_BUILD_TESTS=OFF -DWHISPER_BUILD_EXAMPLES=ON \
      -DCMAKE_C_STANDARD_LIBRARIES=-latomic -DCMAKE_CXX_STANDARD_LIBRARIES=-latomic
  }
  build() { cmake --build build -j 4 --config Release --target whisper-cli; }
  configure && build || {
    echo "Build failed; starting the build over from scratch."
    rm -rf build
    configure && build || {
      # Still failing: download it fresh on the next try (a minute later).
      echo "Build failed again; whisper.cpp will be downloaded again next time."
      cd "$DIR" && rm -rf "$DIR/whisper.cpp"
      exit 1
    }
  }
fi

# 32-bit Pi OS compiles without NEON (the Pi's fast maths) unless asked, and
# whisper.cpp doesn't ask: that build takes over a minute per question. Build
# it again with NEON and swap it in if it works; else keep the slow one.
if [ "$PIPER_ARCH" = armv7l ] && [ ! -f "$DIR/.whisper-neon-tried" ]; then
  echo "Building whisper.cpp again with NEON (about 20 minutes)..."
  NEON="-mcpu=native -mfpu=neon-fp-armv8 -mfloat-abi=hard"
  cd "$DIR/whisper.cpp"
  if cmake -B build-neon -DCMAKE_BUILD_TYPE=Release -DBUILD_SHARED_LIBS=OFF \
       -DWHISPER_BUILD_TESTS=OFF -DWHISPER_BUILD_EXAMPLES=ON -DGGML_NATIVE=OFF \
       -DCMAKE_C_FLAGS="$NEON" -DCMAKE_CXX_FLAGS="$NEON" \
       -DCMAKE_C_STANDARD_LIBRARIES=-latomic -DCMAKE_CXX_STANDARD_LIBRARIES=-latomic \
     && cmake --build build-neon -j 4 --config Release --target whisper-cli \
     && build-neon/bin/whisper-cli --help >/dev/null 2>&1; then
    # BMO may be running the old one ("Text file busy"): copy beside it, then
    # rename over it (allowed while it runs; BMO uses the new one next time).
    cp build-neon/bin/whisper-cli "$CLI.new" && mv -f "$CLI.new" "$CLI"
    echo "whisper: NEON build installed"
  else
    echo "whisper: NEON build failed; keeping the slower one"
  fi
  touch "$DIR/.whisper-neon-tried"
fi

if [ ! -s "$DIR/models/$MODEL" ]; then
  curl -fL --retry 3 -o "$DIR/models/$MODEL.part" "$MODEL_URL"
  mv "$DIR/models/$MODEL.part" "$DIR/models/$MODEL"
fi
if [ ! -s "$DIR/models/$FAST_MODEL" ]; then
  curl -fL --retry 3 -o "$DIR/models/$FAST_MODEL.part" "$FAST_MODEL_URL" \
    && mv "$DIR/models/$FAST_MODEL.part" "$DIR/models/$FAST_MODEL" || rm -f "$DIR/models/$FAST_MODEL.part"
fi

# BMO's voice: the voice model, then the first of these that really speaks:
# Piper 2023.11, Piper 1.2.0, espeak-ng.
# A voice in the newer format (from an earlier install) is downloaded again.
if [ -s "$DIR/models/$VOICE.onnx.json" ] && ! python3 -c "
import json, sys
m = json.load(open(sys.argv[1]))['phoneme_id_map']
sys.exit(any(len(k) > 1 for k in m))" "$DIR/models/$VOICE.onnx.json"; then
  echo "voice: replacing a voice model in the newer format"
  rm -f "$DIR/models/$VOICE.onnx" "$DIR/models/$VOICE.onnx.json"
fi
for ext in onnx onnx.json; do
  if [ ! -s "$DIR/models/$VOICE.$ext" ]; then
    curl -fL --retry 3 -o "$DIR/models/$VOICE.$ext.part" "$VOICE_URL.$ext"
    mv "$DIR/models/$VOICE.$ext.part" "$DIR/models/$VOICE.$ext"
  fi
done
get_piper() {  # [url] [folder name]
  [ -x "$DIR/$2/piper" ] && return 0
  rm -rf /tmp/piper-x && mkdir -p /tmp/piper-x
  curl -fL --retry 3 -o /tmp/piper.tgz "$1" && tar -xzf /tmp/piper.tgz -C /tmp/piper-x \
    && rm -rf "$DIR/$2" && mv /tmp/piper-x/piper "$DIR/$2"
  rm -rf /tmp/piper.tgz /tmp/piper-x
  [ -x "$DIR/$2/piper" ]
}
VOICE_OK=0
for try in "$PIPER_URL piper" "$PIPER_OLD_URL piper-1.2.0"; do
  set -- $try
  if get_piper "$1" "$2"; then
    use_piper "$DIR/$2/piper"
    if tts_ok; then echo "voice: Piper in $2 works"; VOICE_OK=1; break; fi
    echo "voice: Piper in $2 doesn't work here: $(tail -c 300 /tmp/bmo-tts.err)"
  fi
done
if [ "$VOICE_OK" != 1 ]; then
  use_espeak
  touch "$DIR/.piper-failed-v5"
  if tts_ok; then echo "voice: no Piper works; using espeak-ng (more robotic)"; VOICE_OK=1
  else echo "voice: espeak-ng failed too: $(tail -c 300 /tmp/bmo-tts.err)"; fi
fi

install_wake || echo "wake model: not installed (BMO wakes on whisper's text)"

echo "--- check ---"
OK=1
"$CLI" --help >/dev/null 2>&1 && echo "whisper-cli: ok" || { echo "whisper-cli: FAILED"; OK=0; }
# How fast? (BMO gives up after 60 s; a few seconds is normal on a Pi 4.)
python3 -c "
import wave; w = wave.open('/tmp/bmo-3s.wav', 'wb'); w.setnchannels(1); w.setsampwidth(2); w.setframerate(16000)
w.writeframes(bytes(16000 * 2 * 3))"
took() {  # [model] [extra flags...]: seconds to understand 3 s of audio (999: failed)
  local start; start=$(date +%s%N)
  if timeout 120 "$CLI" -m "$DIR/models/$1" -f /tmp/bmo-3s.wav -t 4 -nt -np "${@:2}" >/dev/null 2>&1; then
    echo $(( ($(date +%s%N) - start) / 1000000 ))
  else echo 999000; fi
}
FULL=$(took "$MODEL")
SHORT=$(took "$MODEL" -ac 512)
echo "whisper speed (3 s of audio): $MODEL ${FULL} ms; with the short window (as BMO runs it) ${SHORT} ms"
BEST=$MODEL; BEST_MS=$SHORT
if [ -s "$DIR/models/$FAST_MODEL" ]; then
  Q=$(took "$FAST_MODEL" -ac 512)
  echo "whisper speed (3 s of audio): $FAST_MODEL with the short window ${Q} ms"
  [ "$Q" -lt "$BEST_MS" ] && { BEST=$FAST_MODEL; BEST_MS=$Q; }
fi
echo "$BEST" > "$DIR/whisper-model"
echo "whisper: using $BEST (${BEST_MS} ms)"
if [ "$VOICE_OK" = 1 ]; then echo "speech: ok ($(stat -c %s /tmp/bmo-test.wav) bytes, $(sed -n 2p "$DIR/bmo-tts"))"
else echo "speech: FAILED"; OK=0; fi
ls -la "$DIR/models"
echo "Sound cards (the mic should be listed):"
arecord -l || true

if [ "$OK" != 1 ]; then
  echo "=== not finished: something above FAILED; trying again in a minute ==="
  exit 1
fi
touch "$DIR/.done" "$DIR/.done-v6"
# Restart the board so it starts listening.
systemctl restart transit-display.service || true
echo "=== done $(date) ==="
