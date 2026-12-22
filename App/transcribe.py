"""Runs inside App/speech: turns one file's speech into timed words."""
import json
import os
import sys

src, out, model_dir = sys.argv[1:4]
print("@Loading the speech model (first time: about 500 MB)", flush=True)
from faster_whisper import WhisperModel  # noqa: E402

model = WhisperModel("small", device="cpu", compute_type="int8", download_root=model_dir)
segs, info = model.transcribe(src, word_timestamps=True, vad_filter=True)
words = []
for s in segs:
    words += [{"s": round(w.start, 3), "e": round(w.end, 3), "w": w.word} for w in s.words or []]
    print(f"@Transcribing {min(99, round(100 * s.end / max(info.duration, .1)))}%", flush=True)
with open(out + ".tmp", "w", encoding="utf8") as fh:
    json.dump({"language": info.language, "words": words}, fh, ensure_ascii=False)
os.replace(out + ".tmp", out)
