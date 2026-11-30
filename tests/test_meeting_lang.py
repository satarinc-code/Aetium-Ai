"""ถอดเสียงประชุมหลายภาษา: ตรวจภาษาเองแล้วถอดด้วยภาษานั้น (มีคำนำไทย/อังกฤษ) การ์ดจอไม่พอถอดต่อด้วย CPU"""
import sys
import types
from types import SimpleNamespace

import pytest

import meeting


class FakeModel:
    def __init__(self, name, device="cpu", compute_type=""):
        self.name, self.device, self.calls = name, device, []

    detected = ("th", 0.93)

    def detect_language(self, audio, **k):
        assert k.get("language_detection_segments") == 6
        return (*self.detected, [])

    def transcribe(self, audio, clip_timestamps="0", **o):
        self.calls.append((clip_timestamps, o))
        start = clip_timestamps[0] if isinstance(clip_timestamps, list) else 0.0

        def gen():
            t = start
            while t < 20:            # ไฟล์ยาว 20 วินาที
                if self.device == "cuda" and t >= 10:
                    raise RuntimeError("CUDA out of memory")
                yield SimpleNamespace(start=t, end=t + 5, text=f" ช่วง {t:g} ")
                t += 5
        return gen(), SimpleNamespace(language="th")


@pytest.fixture()
def fake_whisper(monkeypatch):
    made = []

    def mk(*a, **k):
        m = FakeModel(*a, **k)
        made.append(m)
        return m
    monkeypatch.setitem(sys.modules, "faster_whisper", types.SimpleNamespace(WhisperModel=mk, decode_audio=lambda p: "AUDIO"))
    monkeypatch.setattr(meeting, "_models", {})
    monkeypatch.setattr(meeting, "_gpu_ok", True)
    return made


def test_auto_detects_then_uses_language_prompt(fake_whisper, monkeypatch):
    monkeypatch.setattr(meeting, "_devices", lambda: ["cpu"])
    langs = []
    segs, lang = meeting.transcribe("a.mp3", on_lang=langs.append)
    m = fake_whisper[0]
    assert m.name == "large-v3-turbo" and lang == "th" and langs == ["th"]
    o = m.calls[0][1]
    assert o["language"] == "th" and "ภาษาไทย" in o["initial_prompt"] and o["vad_filter"] and not o["condition_on_previous_text"]
    assert [s["text"] for s in segs] == ["ช่วง 0", "ช่วง 5", "ช่วง 10", "ช่วง 15"]


def test_explicit_language_and_options():
    assert meeting.options("en")["language"] == "en" and "Meeting" in meeting.options("en")["initial_prompt"]
    assert meeting.options("ja")["initial_prompt"] is None
    assert {"th", "en", "zh", "ja", "ko"} <= set(meeting.LANGS)


def test_gpu_fallback(fake_whisper, monkeypatch):
    monkeypatch.setitem(sys.modules, "ctranslate2", types.SimpleNamespace(get_cuda_device_count=lambda: 1))
    segs, lang = meeting.transcribe("a.mp3", language="en")
    assert [m.device for m in fake_whisper] == ["cuda", "cpu"]
    assert [s["start"] for s in segs] == [0, 5, 10, 15]        # ไม่ซ้ำ ไม่หาย
    assert fake_whisper[1].calls[0][0] == [10]                   # CPU ถอดต่อจากจุดที่ค้าง
    assert meeting._gpu_ok is False


def test_tool_passes_language(login, monkeypatch):
    import importlib.util
    import db
    import tasks
    import tools2
    from tools import Ctx
    c = login()
    fid = "f" * 32
    db.file_path(fid).write_bytes(b"x")
    db.add_file(fid, c.user["id"], "ประชุม.mp3", "audio/mpeg", 1, "upload", "clean", "")
    monkeypatch.setattr(importlib.util, "find_spec", lambda n: object())
    seen = {}
    monkeypatch.setattr(tasks, "create", lambda uid, title, prompt, kind, payload: seen.update(payload) or {"id": "t1"})
    tools2.transcribe_audio(Ctx(user=c.user), {"file_id": fid, "language": "en"})
    assert seen == {"file_id": fid, "language": "en", "mode": "summary"}
    tools2.transcribe_audio(Ctx(user=c.user), {"file_id": fid, "language": "xx"})
    assert seen["language"] == "auto"


def test_decode_works_with_new_pyav(tmp_path, monkeypatch):
    """faster-whisper 1.2 ส่ง metadata_errors ที่ PyAV 15+ ไม่รับ: ต้องอ่านไฟล์เองได้"""
    pytest.importorskip("av")
    import math
    import struct
    import wave
    p = tmp_path / "s.wav"
    w = wave.open(str(p), "wb")
    w.setnchannels(2), w.setsampwidth(2), w.setframerate(44100)
    w.writeframes(b"".join(struct.pack("<hh", int(8000 * math.sin(i / 20)), 0) for i in range(44100)))
    w.close()

    def broken(*a, **k):
        raise TypeError("open() got an unexpected keyword argument 'metadata_errors'")
    monkeypatch.setitem(sys.modules, "faster_whisper", types.SimpleNamespace(decode_audio=broken))
    a = meeting.decode(str(p))
    assert a.shape == (16000,) and str(a.dtype) == "float32" and 0.05 < abs(a).max() < 0.5


def test_unsure_detection_falls_back_to_default_language(fake_whisper, monkeypatch):
    """เพลงไทยมีดนตรี: Whisper เดาเป็นอังกฤษแค่ 0.66 -> ใช้ภาษาหลัก (ไทย) · อังกฤษชัดๆ 0.95 -> อังกฤษ"""
    monkeypatch.setattr(meeting, "_devices", lambda: ["cpu"])
    monkeypatch.setattr(FakeModel, "detected", ("en", 0.66))
    assert meeting.transcribe("song.m4a")[1] == "th"
    meeting._models.clear()
    monkeypatch.setattr(FakeModel, "detected", ("en", 0.95))
    assert meeting.transcribe("talk.m4a")[1] == "en"
