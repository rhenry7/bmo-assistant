#!/bin/bash
# Trains the "Hey BMO" model in Google Colab with openWakeWord's own train.py,
# in a Python 3.11 environment: Colab's Python (3.13 by Dec 2026) can't install
# the versions that notebook pins (tensorflow 2.8, speexdsp-ns, datasets 2.14).
#
# In a Colab notebook with a T4 GPU, one cell per stage:
#   !bash /content/colab.sh setup      # ~5 min
#   !bash /content/colab.sh data       # ~15 min, several GB on Google's side
#   !bash /content/colab.sh config
#   !bash /content/colab.sh clips      # ~30 min: synthetic "hey beemo"s + near-misses
#   !bash /content/colab.sh real       # optional: BMO's own recordings (real.zip, uploaded)
#   !bash /content/colab.sh augment
#   !bash /content/colab.sh train      # → /content/my_custom_model/hey_bmo.onnx
set -euo pipefail
cd /content
export MPLBACKEND=Agg   # Colab sets its notebook backend, which the 3.11 matplotlib rejects
PY=/content/py311/bin/python
PIP="uv pip install -p $PY"

setup() {
  pip install -q uv
  uv python install 3.11
  [ -x "$PY" ] || uv venv -p 3.11 /content/py311
  $PIP torch==2.1.2 torchaudio==2.1.2 --index-url https://download.pytorch.org/whl/cu121
  $PIP "numpy<2" "pyarrow<15" scipy==1.11.4 "setuptools<70" scikit-learn tqdm pyyaml requests onnx onnxruntime \
    soundfile librosa webrtcvad mutagen==1.47.0 torchinfo==1.8.0 torchmetrics==1.2.0 \
    speechbrain==0.5.14 audiomentations==0.33.0 torch-audiomentations==0.11.0 acoustics==0.2.6 \
    pronouncing==0.2.0 datasets==2.14.6 deep-phonemizer==0.0.19
  $PIP piper-phonemize || $PIP piper-phonemize-cross
  # v2.0.0: openWakeWord's train.py imports its top-level generate_samples.py
  # (newer versions moved it; the notebook's own first cell clones the newest)
  [ -f piper-sample-generator/generate_samples.py ] || { rm -rf piper-sample-generator; \
    git clone -q --depth 1 -b v2.0.0 https://github.com/rhasspy/piper-sample-generator; }
  mkdir -p piper-sample-generator/models
  [ -s piper-sample-generator/models/en_US-libritts_r-medium.pt ] || wget -q -O piper-sample-generator/models/en_US-libritts_r-medium.pt \
    https://github.com/rhasspy/piper-sample-generator/releases/download/v2.0.0/en_US-libritts_r-medium.pt
  [ -d openwakeword ] || git clone -q --depth 1 https://github.com/dscripka/openwakeword
  $PIP --no-deps -e ./openwakeword
  m=openwakeword/openwakeword/resources/models; mkdir -p $m
  for f in embedding_model.onnx embedding_model.tflite melspectrogram.onnx melspectrogram.tflite; do
    [ -s $m/$f ] || wget -q -O $m/$f https://github.com/dscripka/openWakeWord/releases/download/v0.5.1/$f
  done
  # "beemo" isn't in CMUdict, and the DeepPhonemizer model train.py would
  # download for it is gone (its S3 link returns an error page): give
  # pronouncing the word directly, so the phonemizer is never loaded.
  grep -q "BMO: " openwakeword/openwakeword/data.py || $PY - <<'EOF'
p = "openwakeword/openwakeword/data.py"
s = open(p).read()
add = ('\npronouncing.init_cmu()  # BMO: "beemo" is not in CMUdict; the DeepPhonemizer download is dead\n'
       'for _w in ("beemo", "beemoh"):\n    pronouncing.lookup[_w] = ["B IY1 M OW0"]\n')
open(p, "w").write(s.replace("import pronouncing\n", "import pronouncing\n" + add, 1))
EOF
  $PY -c "import torch; print('torch', torch.__version__, 'GPU:', torch.cuda.is_available())"
  echo "SETUP DONE"
}

data() {
  cat > /content/download.py <<'EOF'
import os, numpy as np, scipy.io.wavfile, datasets
from pathlib import Path
from tqdm import tqdm

def save(folder, rows, n=None):
    os.makedirs(folder, exist_ok=True)
    for i, row in enumerate(tqdm(rows, total=n, desc=folder)):
        if n and i >= n:
            break
        name = row["audio"]["path"].split("/")[-1].rsplit(".", 1)[0] + ".wav"
        scipy.io.wavfile.write(os.path.join(folder, name), 16000, (row["audio"]["array"] * 32767).astype(np.int16))

if not (os.path.isdir("mit_rirs") and os.listdir("mit_rirs")):
    save("mit_rirs", datasets.load_dataset("davidscripka/MIT_environmental_impulse_responses", split="train", streaming=True))
if not (os.path.isdir("audioset_16k") and os.listdir("audioset_16k")):
    # AudioSet is parquet now (data/bal_train/NN.parquet), not the notebook's .tar
    import io, pyarrow.parquet as pq, soundfile as sf, librosa
    os.makedirs("audioset_16k", exist_ok=True)
    t = pq.read_table("audioset/00.parquet")
    col = [c for c in t.column_names if "audio" in c.lower() or "flac" in c.lower()][0]
    for i, a in enumerate(tqdm(t.column(col).to_pylist(), desc="audioset_16k")):
        try:
            y, sr = sf.read(io.BytesIO(a["bytes"] if isinstance(a, dict) else a), dtype="float32")
        except Exception:
            continue
        y = y.mean(axis=1) if y.ndim > 1 else y
        y = librosa.resample(y, orig_sr=sr, target_sr=16000) if sr != 16000 else y
        scipy.io.wavfile.write(f"audioset_16k/as_{i}.wav", 16000, (np.clip(y, -1, 1) * 32767).astype(np.int16))
if not os.path.isdir("fma"):
    fma = datasets.load_dataset("rudraml/fma", name="small", split="train", streaming=True)
    save("fma", fma.cast_column("audio", datasets.Audio(sampling_rate=16000)), n=3600 // 30)   # 1 hour
EOF
  mkdir -p audioset
  [ -s audioset/00.parquet ] || wget -q -O audioset/00.parquet \
    https://huggingface.co/datasets/agkphysics/AudioSet/resolve/main/data/bal_train/00.parquet
  $PY /content/download.py
  for f in openwakeword_features_ACAV100M_2000_hrs_16bit.npy validation_set_features.npy; do
    [ -s $f ] || wget -q https://huggingface.co/datasets/davidscripka/openwakeword_features/resolve/main/$f
  done
  ls mit_rirs | wc -l; ls audioset_16k | wc -l; ls fma | wc -l; ls -la *.npy
  echo "DATA DONE"
}

config() {  # N_SAMPLES=20000 STEPS=50000 bash colab.sh config: a bigger run
  N_SAMPLES=${N_SAMPLES:-5000} STEPS=${STEPS:-20000} $PY - <<'EOF'
import os, yaml
N_SAMPLES, STEPS = int(os.environ["N_SAMPLES"]), int(os.environ["STEPS"])
c = yaml.safe_load(open("openwakeword/examples/custom_model.yml"))
print("default keys:", sorted(c))
c.update({
    "model_name": "hey_bmo",
    # Piper reads "BMO" as letters: spell the sound out
    "target_phrase": ["hey beemo", "hey bee mo", "hey beemoh", "hi beemo", "okay beemo"],
    # close-sounding real words: the model must NOT fire on these
    "custom_negative_phrases": [
        "hey demo", "hey nemo", "hey memo", "hey emo", "hey mo", "hey bo", "hey bob", "hey bro",
        "hey beam", "hey bean", "hey beetle", "hey beto", "hey primo", "hey gizmo", "hey elmo",
        "hey bingo", "hey ben", "hey me", "hey you", "hey there", "hey everybody", "hey google",
        "hey siri", "alexa", "be more careful", "maybe more", "bee movie", "beam me up", "BMW",
        "B and O", "they beat him", "hey can you pass me the remote", "what's the weather",
        "when is the next G train", "what was the score of the game"],
    "n_samples": N_SAMPLES, "n_samples_val": N_SAMPLES // 5, "steps": STEPS,
    "target_accuracy": 0.7, "target_recall": 0.5, "target_false_positives_per_hour": 0.2,
    "background_paths": ["./audioset_16k", "./fma"],
    "false_positive_validation_data_path": "validation_set_features.npy",
    "feature_data_files": {"ACAV100M_sample": "openwakeword_features_ACAV100M_2000_hrs_16bit.npy"},
})
yaml.dump(c, open("my_model.yaml", "w"))
print(open("my_model.yaml").read())
EOF
  echo "CONFIG DONE"
}

# BMO's own recordings: scripts/cut-clips.py and pack-clips.sh make real.zip
# (positive/ and negative/ WAVs); upload it to /content. A fifth of each is
# kept for the test set; the rest is copied REPEAT times (each copy gets its
# own noise and echo in augment), so 50 real voices count next to 5000
# synthetic ones. Run after clips, before augment; rerunning replaces them.
real() {
  [ -s real.zip ] || { echo "upload real.zip to /content first"; exit 1; }
  D=my_custom_model/hey_bmo
  [ -d $D/positive_train ] || { echo "run clips first"; exit 1; }
  rm -rf real && mkdir real && unzip -q real.zip -d real
  REPEAT=${REPEAT:-10} $PY - <<'EOF'
import os, shutil, zlib
from pathlib import Path
D, repeat = Path("my_custom_model/hey_bmo"), int(os.environ["REPEAT"])
for old in D.glob("*/real_*.wav"):
    old.unlink()
for kind, train, test in [("positive", "positive_train", "positive_test"),
                          ("negative", "negative_train", "negative_test")]:
    clips = sorted(Path("real", kind).glob("*.wav"))
    n_test = 0
    for c in clips:
        if zlib.crc32(c.name.encode()) % 5 == 0:     # the same fifth every run
            shutil.copy(c, D / test / f"real_{c.stem}.wav"); n_test += 1
        else:
            for k in range(repeat):
                shutil.copy(c, D / train / f"real_{c.stem}_{k}.wav")
    print(f"{kind}: {len(clips) - n_test} clips x{repeat} for training, {n_test} for testing")
EOF
  echo "REAL DONE"
}

step() { $PY openwakeword/openwakeword/train.py --training_config my_model.yaml "$@"; }

case "${1:-}" in
  setup) setup ;;
  data) data ;;
  config) config ;;
  clips) step --generate_clips; echo "CLIPS DONE" ;;
  real) real ;;
  augment) step --augment_clips --overwrite; echo "AUGMENT DONE" ;;
  train) step --train_model; ls -la my_custom_model/*.onnx my_custom_model/*.tflite 2>/dev/null; echo "TRAIN DONE" ;;
  *) echo "usage: colab.sh setup|data|config|clips|real|augment|train"; exit 1 ;;
esac
