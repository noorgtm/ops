"""Speech to text on your own computer with faster-whisper. Optional."""

import importlib.util
import os
import threading

RATE = 16000
_lock = threading.Lock()
_model = None


def installed():
    return importlib.util.find_spec("faster_whisper") is not None


def transcribe(pcm, hint=""):
    """pcm is 16-bit mono audio at 16 kHz. Nothing is written to disk."""
    global _model
    if not installed():
        raise ValueError("Install requirements-audio.txt to transcribe audio")
    import numpy
    audio = numpy.frombuffer(pcm[:len(pcm) // 2 * 2], dtype="<i2").astype("float32") / 32768
    if len(audio) < RATE * 0.3:
        return ""
    with _lock:                             # one clip at a time keeps lines in order
        if _model is None:
            from faster_whisper import WhisperModel
            _model = WhisperModel(os.environ.get("WHISPER_MODEL", "base.en"), device="auto", compute_type="int8")
        segments, _ = _model.transcribe(audio, beam_size=1, vad_filter=True,
                                        condition_on_previous_text=False, initial_prompt=hint or None)
        return " ".join(s.text.strip() for s in segments if s.no_speech_prob < 0.6).strip()
