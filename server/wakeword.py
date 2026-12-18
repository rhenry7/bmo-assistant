"""BMO's own "Hey BMO" detector: the small model trained in wake-model/
(openWakeWord's recipe), run on every 80 ms of mic audio.

The same three steps as openWakeWord's streaming Model.predict, with only
numpy and onnxruntime (openWakeWord itself pulls in scipy and scikit-learn):
  audio → melspectrogram.onnx → embedding_model.onnx (one 96-number embedding
  per 80 ms) → hey_bmo.onnx on the last 16 embeddings (1.28 s) → a score 0..1.
The two feature models are openWakeWord's (v0.5.1, Apache 2.0), in data/wake/.
"""

from pathlib import Path

CHUNK = 1280            # 80 ms of 16 kHz audio: one embedding, one score
MEL_CONTEXT = 160 * 3   # each chunk's melspectrogram also sees 30 ms before it
MEL_KEEP = 10 * 97      # melspectrogram frames kept (10 s)
MEL_WINDOW = 76         # frames per embedding
WARM_UP = 5             # openWakeWord ignores its first 5 scores (buffers still filling)


class WakeWord:
    def __init__(self, folder, model="hey_bmo.onnx", threads=1):
        import numpy as np
        import onnxruntime as ort
        self.np = np
        folder = Path(folder)
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = threads
        opts.inter_op_num_threads = threads

        def session(name):
            return ort.InferenceSession(str(folder / name), sess_options=opts,
                                        providers=["CPUExecutionProvider"])
        self.mel = session("melspectrogram.onnx")
        self.embed = session("embedding_model.onnx")
        self.wake = session(model)
        self.wake_input = self.wake.get_inputs()[0].name
        self.frames = self.wake.get_inputs()[0].shape[1]   # 16 embeddings
        self.reset()

    def reset(self):
        np = self.np
        self.pending = np.zeros(0, dtype=np.int16)    # under one CHUNK, not scored yet
        self.raw = np.zeros(0, dtype=np.int16)        # the last CHUNK + MEL_CONTEXT samples
        self.mels = np.ones((MEL_WINDOW, 32), dtype=np.float32)
        self.features = np.zeros((0, 96), dtype=np.float32)
        self.scored = 0

    def feed(self, pcm):
        """16-bit mono 16 kHz bytes (any length) → the highest score of the
        80 ms chunks they completed (0.0 if none)."""
        np = self.np
        audio = np.concatenate([self.pending, np.frombuffer(pcm, dtype=np.int16)])
        best = 0.0
        while len(audio) >= CHUNK:
            best = max(best, self._chunk(audio[:CHUNK]))
            audio = audio[CHUNK:]
        self.pending = audio
        return best

    def _chunk(self, chunk):
        np = self.np
        self.raw = np.concatenate([self.raw, chunk])[-(CHUNK + MEL_CONTEXT):]
        spec = self.mel.run(None, {"input": self.raw.astype(np.float32)[None, :]})[0]
        spec = np.squeeze(spec) / 10 + 2     # openWakeWord's match to Google's own features
        self.mels = np.vstack([self.mels, spec])[-MEL_KEEP:]
        window = self.mels[-MEL_WINDOW:].astype(np.float32)[None, :, :, None]
        emb = self.embed.run(None, {"input_1": window})[0].reshape(1, 96)
        self.features = np.vstack([self.features, emb])[-self.frames:]
        self.scored += 1
        if len(self.features) < self.frames or self.scored <= WARM_UP:
            return 0.0
        score = self.wake.run(None, {self.wake_input: self.features[None, :, :]})[0]
        return float(score.reshape(-1)[0])


def load(folder, model="hey_bmo.onnx", log=print):
    """The detector, or None (and why, in the log) if numpy/onnxruntime or the
    model files aren't there."""
    try:
        return WakeWord(folder, model)
    except Exception as e:
        log(f"voice: no wake model ({type(e).__name__}: {e}); listening for 'Hey BMO' in whisper's text")
        return None
