# Training BMO's voice: English with a Korean accent

BMO's voice is a Piper voice fine-tuned on a Korean woman speaking English,
from the **L2-ARCTIC** corpus (Texas A&M): 24 non-native English speakers
recorded for research, about an hour of read sentences each. The Korean
women are **HJK** and **YDCK**. License: **CC BY-NC 4.0**, so personal,
non-commercial use, with credit (below). Piper's ready-made Korean voice
can't do this: it only learned Korean, so its English comes out garbled.

## 1. Get the data (you, ~10 minutes)

1. Fill in the form at https://psi.engr.tamu.edu/l2-arctic-corpus/
   (name, email, affiliation; agree to the license). A download link arrives
   by email, usually right away ("Access to L2-ARCTIC corpus"; check spam).
2. Download and unzip it (Google Drive), e.g. to `~/Downloads/l2arctic_release_v5.0`.

## 2. Pick the speaker (Mac)

```
./training/prepare_l2arctic.sh ~/Downloads/l2arctic_release_v5.0 --preview
afplay training/preview/HJK.wav; afplay training/preview/YDCK.wav
```

Each preview is her first six sentences. Pick the one closest to the sound
you want for BMO (pitch is raised afterwards anyway: `pitch` in config).

## 3. Prepare the training set (Mac)

```
./training/prepare_l2arctic.sh ~/Downloads/l2arctic_release_v5.0 YDCK   # or HJK
```

Makes `training/dataset/YDCK/` (22,050 Hz mono clips, silence trimmed,
`metadata.csv`) and `training/dataset/YDCK.tar.gz` to upload.

## 4. Train on a rented GPU (you start it; ~7-15 hours, unattended)

Rent a Linux machine with an NVIDIA GPU and a PyTorch + CUDA image
(RunPod, vast.ai, Lambda...). An **RTX 3090/4090** is the cheap choice;
an **H100** is about twice as fast for more per hour. Give it ~30 GB of disk.

Piper's own timing guide, for ~1 hour of audio at 2,000 epochs:

| GPU | Time per epoch | 2,000 epochs |
|---|---|---|
| H100 (batch 48) | ~13 s | ~7 h |
| RTX 3090 (batch 24-32) | ~25 s | ~14 h |

`EPOCHS=1000` halves it; Piper's recipe for small voices is 2,000.

Copy `train_on_gpu.sh` and the dataset over, then run it inside `tmux` so it
survives a dropped connection:

```
scp training/train_on_gpu.sh training/dataset/YDCK.tar.gz gpu:~/bmo/   # keep dataset/ beside the script:
ssh gpu 'mkdir -p ~/bmo/dataset && mv ~/bmo/YDCK.tar.gz ~/bmo/dataset/'
ssh gpu
tmux new -s bmo
cd ~/bmo && SPEAKER=YDCK BATCH=32 bash train_on_gpu.sh 2>&1 | tee train.log
```

It installs Piper's training code (v1.8.0), downloads the starting voice
(Lessac medium, 846 MB), trains, exports the voice and writes three test
lines to `out/samples/`. If it stops, run the same command again: it resumes
from the last checkpoint. **Stop the rented machine when it's done.**

## 5. Install it for BMO (Mac, then the Pi)

```
scp 'gpu:~/bmo/out/en_US-bmo_ko-medium.onnx*' voice/models/
```

In `config.json` → `voice`: `"voiceName": "en_US-bmo_ko-medium"` (and try
`"pitch"` from 1.0 to 1.2). Copy both files to the Pi's `/opt/bmo-voice/models/`.

## Credit

Voice trained on the L2-ARCTIC corpus: G. Zhao, S. Sonsaat, A. Silpachai,
I. Lucic, E. Chukharev-Hudilainen, J. Levis, R. Gutierrez-Osuna,
"L2-ARCTIC: A Non-Native English Speech Corpus," Interspeech 2018.
Licensed CC BY-NC 4.0. Fine-tuned from Piper's Lessac medium checkpoint.
