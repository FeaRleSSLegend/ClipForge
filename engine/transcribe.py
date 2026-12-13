"""Speech to text with word-level timestamps (faster-whisper)."""
from __future__ import annotations

import os
import sys

from .util import load_audio, probe

_MODEL_CACHE: dict = {}


def _add_cuda_dll_dirs():
    """On Windows, pip-installed CUDA libs (setup_gpu.bat) live in site-packages/nvidia/*/bin."""
    import sys

    if sys.platform != "win32":
        return
    import site
    from pathlib import Path

    for sp in site.getsitepackages() + [site.getusersitepackages()]:
        for b in Path(sp).glob("nvidia/*/bin"):
            try:
                os.add_dll_directory(str(b))
                os.environ["PATH"] = str(b) + os.pathsep + os.environ.get("PATH", "")
            except Exception:
                pass


_add_cuda_dll_dirs()


def _cuda_libs_present() -> bool:
    """Only try the GPU when NVIDIA's runtime files can actually be loaded.
    If they're missing, CTranslate2 doesn't raise an error: on Windows it ends the whole process."""
    try:
        import ctranslate2
        if ctranslate2.get_cuda_device_count() <= 0:
            return False
    except Exception:
        return False
    if sys.platform != "win32":
        return True
    import ctypes
    for dll in ("cublas64_12.dll", "cublasLt64_12.dll", "cudnn64_9.dll", "cudnn_ops64_9.dll", "cudnn_cnn64_9.dll"):
        try:
            ctypes.WinDLL(dll)
        except OSError:
            return False
    return True


def _load(model_size: str):
    try:  # CUDA libraries from the optional GPU pack (installed app)
        from . import gpupack
        gpupack.add_dll_dirs()
    except Exception:
        pass
    key = model_size
    if key in _MODEL_CACHE:
        return _MODEL_CACHE[key]
    from faster_whisper import WhisperModel

    model = None
    errs = []
    want = os.environ.get("CLIPFORGE_DEVICE", "auto")
    attempts = []
    if want == "cuda" or (want == "auto" and _cuda_libs_present()):
        attempts.append(("cuda", "float16"))
    attempts.append(("cpu", "int8"))
    for dev, ct in attempts:
        try:
            model = WhisperModel(model_size, device=dev, compute_type=ct)
            model._cf_device = dev
            break
        except Exception as e:  # no CUDA / missing cuDNN -> fall back to CPU
            errs.append(f"{dev}: {e}")
    if model is None:
        raise RuntimeError("Could not load Whisper model: " + " | ".join(errs))
    _MODEL_CACHE[key] = model
    return model


def transcribe(path: str, model_size: str = "small", language: str | None = None,
               progress=lambda p, msg="": None) -> dict:
    duration = probe(path)["duration"] or 1.0
    progress(0.0, f"Loading speech model ({model_size})")
    model = _load(model_size)

    # Decode with ffmpeg ourselves: faster-whisper's own decoder (PyAV) breaks on newer PyAV versions,
    # and ffmpeg handles every container/codec anyway.
    progress(0.0, "Reading audio")
    samples = load_audio(path, 16000)
    if len(samples) < 1600:
        return {"language": None, "duration": duration, "segments": [], "engine": "none"}

    def _run(m):
        # Batched pipeline: transcribes many speech chunks at once (several times faster, esp. on GPU)
        try:
            from faster_whisper import BatchedInferencePipeline

            bp = BatchedInferencePipeline(m)
            segs, info = bp.transcribe(
                samples, language=language or None, word_timestamps=True, vad_filter=True,
                batch_size=16 if getattr(m, "_cf_device", "cpu") == "cuda" else 8, beam_size=5,
            )
        except Exception:
            segs, info = m.transcribe(
                samples, language=language or None, word_timestamps=True, vad_filter=True,
                vad_parameters={"min_silence_duration_ms": 500}, beam_size=5, condition_on_previous_text=False,
            )
        out = []
        for s in segs:  # generator: transcription happens while iterating
            words = [{"start": round(w.start, 3), "end": round(w.end, 3), "word": w.word,
                      "probability": round(w.probability, 3)} for w in (s.words or [])]
            out.append({"start": round(s.start, 3), "end": round(s.end, 3), "text": s.text, "words": words,
                        "no_speech_prob": round(getattr(s, "no_speech_prob", 0.0), 3)})
            progress(min(0.99, s.end / duration), f"Transcribing {int(100 * s.end / duration)}%")
        return out, info

    try:
        segments, info = _run(model)
    except Exception as e:
        # CUDA can load but fail at runtime (missing cuBLAS/cuDNN DLLs) -> retry on CPU
        if getattr(model, "_cf_device", "cpu") == "cuda":
            _MODEL_CACHE.pop(model_size, None)
            os.environ["CLIPFORGE_DEVICE"] = "cpu"
            from faster_whisper import WhisperModel

            model = WhisperModel(model_size, device="cpu", compute_type="int8")
            model._cf_device = "cpu"
            _MODEL_CACHE[model_size] = model
            segments, info = _run(model)
        else:
            raise e
    progress(1.0, "Transcript ready")
    return {"language": info.language, "duration": duration, "segments": segments,
            "engine": f"faster-whisper/{model_size}/{getattr(model, '_cf_device', '?')}"}


def all_words(transcript: dict) -> list[dict]:
    words = []
    for s in transcript.get("segments", []):
        for w in s.get("words") or []:
            t = w["word"].strip()
            if t:
                words.append({"start": float(w["start"]), "end": float(w["end"]), "text": t,
                              "p": float(w.get("probability", 1.0))})
    words.sort(key=lambda w: w["start"])
    # fix overlaps / zero-length words
    for i, w in enumerate(words):
        if w["end"] <= w["start"]:
            w["end"] = w["start"] + 0.08
        if i + 1 < len(words) and w["end"] > words[i + 1]["start"]:
            w["end"] = max(w["start"] + 0.04, words[i + 1]["start"])
    return words
