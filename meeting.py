"""ถอดเสียงไฟล์ประชุม + สรุปมติ งานที่ต้องทำ และผู้รับผิดชอบ (แนว AMD GAIA) ทำในเครื่องทั้งหมด

ไฟล์เสียง/วิดีโอ (mp3 m4a wav mp4 ...) -> faster-whisper ถอดพร้อมเวลา -> โมเดลสรุป -> ไฟล์ Word
ไฟล์ยาวทำเป็นงานเบื้องหลัง (tasks.py) บันทึกส่วนที่ถอดแล้วเป็นจุดพัก
"""
from __future__ import annotations

import threading

import config
import db

AUDIO_EXT = (".mp3", ".m4a", ".wav", ".mp4", ".ogg", ".webm", ".aac", ".flac", ".wma", ".mkv", ".mov",
             ".avi", ".3gp", ".opus", ".amr")
_lock = threading.Lock()
SUMMARY_SYSTEM = ("คุณคือเลขานุการการประชุม สรุปจากบันทึกเสียงที่ถอดมา (อาจมีคำผิด) เป็นภาษาไทย รูปแบบ:\n"
                  "# สรุปการประชุม\n## ประเด็นที่คุย\n- ...\n## มติที่ประชุม\n- ...\n"
                  "## งานที่ต้องทำ\n| งาน | ผู้รับผิดชอบ | กำหนดเสร็จ |\n|---|---|---|\n| ... | ... | ... |\n"
                  "ถ้าไม่ระบุผู้รับผิดชอบ/วันที่ ให้เขียน 'ไม่ระบุ' ห้ามแต่งข้อมูลที่ไม่มีในบันทึก")


# ภาษาหลักที่เลือกได้ (Whisper รู้จัก ~100 ภาษา: "auto" ให้ตรวจเอง)
LANGS = {"auto": "ตรวจเอง", "th": "ไทย", "en": "อังกฤษ", "zh": "จีน", "ja": "ญี่ปุ่น", "ko": "เกาหลี", "vi": "เวียดนาม",
         "lo": "ลาว", "my": "พม่า", "km": "เขมร", "ms": "มลายู", "id": "อินโดนีเซีย", "hi": "ฮินดี", "fr": "ฝรั่งเศส",
         "de": "เยอรมัน", "es": "สเปน", "ru": "รัสเซีย", "ar": "อาหรับ"}
# คำนำช่วยให้ถอดไทย/อังกฤษแม่นขึ้น (สะกดชื่อเฉพาะ คำอังกฤษที่ปนในประชุมไทย)
PROMPTS = {"th": "บันทึกการประชุมภาษาไทย มีคำภาษาอังกฤษปนบ้าง เช่น meeting, project, deadline, report, KPI, budget",
           "en": "Meeting transcript. Speakers discuss the agenda, decisions, action items, owners and deadlines."}
_models: dict = {}
DETECT_MIN = 0.8   # ทดสอบจริง: เพลงไทยที่มีดนตรีถูกเดาเป็นอังกฤษ 0.66 · เสียงพูดชัดมักได้ > 0.9


def _load(name: str, device: str):
    from faster_whisper import WhisperModel
    key = (name, device)
    with _lock:
        if key not in _models:
            _models[key] = WhisperModel(name, device=device, compute_type="int8_float16" if device == "cuda" else "int8")
    return _models[key]


_gpu_ok = True


def _devices() -> list[str]:
    if not _gpu_ok:
        return ["cpu"]
    try:
        import ctranslate2
        import ctypes.util
        import os
        # Windows: ไม่มี cuBLAS (ไม่ได้ติดตั้ง CUDA) โหลดโมเดลบนการ์ดจอได้แต่ถอดไม่ได้ ข้ามไปใช้ CPU เลย
        if os.name == "nt" and not ctypes.util.find_library("cublas64_12"):
            return ["cpu"]
        return (["cuda"] if ctranslate2.get_cuda_device_count() > 0 else []) + ["cpu"]
    except Exception:
        return ["cpu"]


def _whisper(progress=None):
    """โมเดลแม่นที่สุดก่อน (large-v3-turbo ~1.6 GB ดาวน์โหลดครั้งแรก ฟรี) ถ้าโหลดไม่ได้ (ออฟไลน์) ใช้ตัวเล็ก"""
    names = list(dict.fromkeys([config.MEETING_WHISPER_MODEL, config.WHISPER_MODEL]))
    err = None
    for name in names:
        for dev in _devices():
            try:
                if progress and (name, dev) not in _models:
                    progress(f"กำลังเตรียมโมเดลถอดเสียง {name} (ครั้งแรกต้องดาวน์โหลด ~1.6 GB ฟรี)")
                return _load(name, dev), name, dev
            except Exception as e:   # ไม่มีเน็ต/การ์ดจอไม่พอ: ลองตัวถัดไป
                err = e
    raise RuntimeError(f"โหลดโมเดลถอดเสียงไม่ได้: {err}")


def _ts(sec: float) -> str:
    sec = int(sec)
    return f"{sec // 3600:02d}:{sec % 3600 // 60:02d}:{sec % 60:02d}"


def decode(path: str):
    """อ่านไฟล์เสียง/วิดีโอเป็นเสียงโมโน 16 kHz · faster-whisper 1.2 ใช้ไม่ได้กับ PyAV 15+ (metadata_errors) จึงมีตัวอ่านเอง"""
    try:
        from faster_whisper import decode_audio
        return decode_audio(path)
    except TypeError:
        pass
    import gc

    import av
    import numpy as np
    rs = av.audio.resampler.AudioResampler(format="s16", layout="mono", rate=16000)
    chunks = []
    with av.open(path, mode="r") as c:
        if not c.streams.audio:
            raise ValueError("ไฟล์นี้ไม่มีเสียง (มีแต่ภาพ)")
        frames = c.decode(audio=0)
        while True:
            try:
                fr = next(frames)
            except StopIteration:
                break
            except av.error.InvalidDataError:   # เฟรมเสียหาย: ข้าม
                continue
            chunks += [o.to_ndarray().reshape(-1) for o in rs.resample(fr)]
        chunks += [o.to_ndarray().reshape(-1) for o in rs.resample(None)]
    del rs
    gc.collect()
    return np.concatenate(chunks).astype(np.float32) / 32768.0 if chunks else np.zeros(0, dtype=np.float32)


def options(language: str) -> dict:
    lang = None if language in ("", "auto", None) else language
    o = {"language": lang, "vad_filter": True, "beam_size": 5, "condition_on_previous_text": False,
         "initial_prompt": PROMPTS.get(lang or "")}
    if lang is None:
        o["language_detection_segments"] = 6   # สุ่มฟังหลายช่วง ไม่ตัดสินจาก 30 วินาทีแรกอย่างเดียว
    return o


def transcribe(path: str, start_at: float = 0.0, on_segment=None, language: str = "auto", progress=None,
               on_lang=None) -> tuple[list[dict], str]:
    """คืน (ช่วงข้อความ, ภาษาที่ใช้) · การ์ดจอไม่พอ (เช่น ใช้ร่วมกับ Ollama) ระหว่างถอด -> ถอดต่อจากจุดเดิมด้วย CPU"""
    global _gpu_ok
    out: list[dict] = []
    audio = None
    while True:
        model, name, dev = _whisper(progress)
        try:
            if audio is None:
                audio = decode(path)
            if language in ("", "auto", None):
                # ตรวจภาษาก่อน (ฟังหลายช่วง) แล้วถอดด้วยภาษานั้นพร้อมคำนำ ไทย/อังกฤษจึงแม่นเท่ากับเลือกเอง
                lang, prob, _ = model.detect_language(audio, vad_filter=True, language_detection_segments=6)
                # ไม่มั่นใจ (เพลง เสียงดนตรี เสียงรบกวน) ใช้ภาษาหลักของผู้ใช้ (ค่าเริ่มต้นไทย) แทนการเดา
                language = lang if prob >= DETECT_MIN else config.MEETING_DEFAULT_LANG
            o = options(language)
            segs, info = model.transcribe(audio, clip_timestamps=[start_at] if start_at else "0", **o)
            language = o["language"] or info.language   # รอบต่อไป (ถ้าต้องเปลี่ยนเครื่องถอด) ใช้ภาษาเดิม
            if on_lang:
                on_lang(language)
            for s in segs:
                d = {"start": round(s.start, 1), "end": round(s.end, 1), "text": s.text.strip()}
                if not d["text"]:
                    continue
                out.append(d)
                start_at = d["end"]
                if on_segment:
                    on_segment(d)
            if not out and o["vad_filter"] and not start_at and len(audio) > 16000 * 10:
                # VAD ตัดหมด (เช่น พูดคลอเพลง เสียงร้อง) ถอดใหม่แบบไม่ตัดช่วงเงียบ
                o["vad_filter"] = False
                for s in model.transcribe(audio, **o)[0]:
                    d = {"start": round(s.start, 1), "end": round(s.end, 1), "text": s.text.strip()}
                    if d["text"]:
                        out.append(d)
                        if on_segment:
                            on_segment(d)
            return out, language
        except Exception:
            if dev != "cuda":
                raise
            _gpu_ok = False
            with _lock:
                _models.pop((name, dev), None)


def run(user: dict, cp: dict, progress) -> str:
    """cp = {"file_id": ..., "segments": [...]} progress(ข้อความ)"""
    f = db.get_file(cp["file_id"], user["id"])
    if not f:
        raise FileNotFoundError("ไม่พบไฟล์เสียง")
    if not cp.get("finished"):
        segs = cp.setdefault("segments", [])
        start_at = segs[-1]["end"] if segs else 0.0
        count = {"n": 0}

        def on_seg(d):
            segs.append(d)
            count["n"] += 1
            if count["n"] % 20 == 0:
                import tasks
                tasks.update(cp.get("task_id", ""), checkpoint=cp)
                progress(f"ถอดเสียงถึง {_ts(d['end'])}")

        _, lang = transcribe(str(db.file_path(f["id"])), start_at, on_seg, cp.get("lang") or cp.get("language") or "auto",
                             progress, on_lang=lambda x: cp.__setitem__("lang", x))   # ถอดต่อหลังหยุดพัก: ใช้ภาษาเดิม
        cp["lang"] = lang
        cp["finished"] = True
    lines = [f"[{_ts(s['start'])}] {s['text']}" for s in cp["segments"]]
    transcript = (f"(ภาษา: {LANGS.get(cp.get('lang', ''), cp.get('lang', ''))})\n" if cp.get("lang") else "") + "\n".join(lines)
    if cp.get("mode") == "full":
        progress("กำลังบันทึกไฟล์")
        return save_full(user, f["name"], transcript)
    progress("กำลังสรุป")
    return summarize_and_save(user, f["name"], transcript)


def save_full(user: dict, name: str, transcript: str) -> str:
    """ถอดเต็มทุกคำ ไม่สรุป: ข้อความจากตัวถอดเสียงตรงๆ ไม่ผ่านโมเดลแชต (ไม่มีการตัดหรือเรียบเรียงใหม่)"""
    from tools import Ctx, save_document
    base = name.rsplit(".", 1)[0]
    ctx = Ctx(user=user, mode="background")
    doc = save_document(ctx, {"filename": f"ถอดเสียงเต็ม - {base}.docx", "content": f"# ถอดเสียงเต็ม: {name}\n\n{transcript}"})
    txt = save_document(ctx, {"filename": f"ถอดเสียงเต็ม - {base}.txt", "content": transcript})
    head = transcript[:1500] + ("\n…" if len(transcript) > 1500 else "")
    return f"ถอดเสียงเต็มทุกคำ (ไม่สรุป)\n\n{head}\n\n📄 Word: {doc['download_url']}\n📄 ข้อความล้วน: {txt['download_url']}"


def summarize_and_save(user: dict, name: str, transcript: str) -> str:
    import agent
    import context
    from tools import Ctx, save_document
    body = context.select(transcript, "มติ งาน มอบหมาย รับผิดชอบ กำหนด สรุป", 12000)
    summary = agent.complete(user, SUMMARY_SYSTEM, f"บันทึกการประชุม ({name}):\n{body}", max_tokens=2500)
    doc = summary.strip() + "\n\n## บันทึกเสียงฉบับเต็ม\n" + transcript[:200000]
    base = name.rsplit(".", 1)[0]
    f = save_document(Ctx(user=user, mode="background"), {"filename": f"สรุปประชุม - {base}.docx", "content": doc})
    return f"{summary.strip()[:1500]}\n\n📄 สรุป + บันทึกเต็ม: {f['download_url']}"
