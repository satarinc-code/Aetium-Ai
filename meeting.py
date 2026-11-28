"""ถอดเสียงไฟล์ประชุม + สรุปมติ งานที่ต้องทำ และผู้รับผิดชอบ (แนว AMD GAIA) ทำในเครื่องทั้งหมด

ไฟล์เสียง/วิดีโอ (mp3 m4a wav mp4 ...) -> faster-whisper ถอดพร้อมเวลา -> โมเดลสรุป -> ไฟล์ Word
ไฟล์ยาวทำเป็นงานเบื้องหลัง (tasks.py) บันทึกส่วนที่ถอดแล้วเป็นจุดพัก
"""
from __future__ import annotations

import threading

import config
import db

AUDIO_EXT = (".mp3", ".m4a", ".wav", ".mp4", ".ogg", ".webm", ".aac", ".flac", ".wma", ".mkv", ".mov")
_model = None
_lock = threading.Lock()
SUMMARY_SYSTEM = ("คุณคือเลขานุการการประชุม สรุปจากบันทึกเสียงที่ถอดมา (อาจมีคำผิด) เป็นภาษาไทย รูปแบบ:\n"
                  "# สรุปการประชุม\n## ประเด็นที่คุย\n- ...\n## มติที่ประชุม\n- ...\n"
                  "## งานที่ต้องทำ\n| งาน | ผู้รับผิดชอบ | กำหนดเสร็จ |\n|---|---|---|\n| ... | ... | ... |\n"
                  "ถ้าไม่ระบุผู้รับผิดชอบ/วันที่ ให้เขียน 'ไม่ระบุ' ห้ามแต่งข้อมูลที่ไม่มีในบันทึก")


def _whisper():
    global _model
    from faster_whisper import WhisperModel
    with _lock:
        if _model is None:
            _model = WhisperModel(config.WHISPER_MODEL, device="auto", compute_type="int8")
    return _model


def _ts(sec: float) -> str:
    sec = int(sec)
    return f"{sec // 3600:02d}:{sec % 3600 // 60:02d}:{sec % 60:02d}"


def transcribe(path: str, start_at: float = 0.0, on_segment=None) -> list[dict]:
    segs, _ = _whisper().transcribe(path, language="th", vad_filter=True,
                                    clip_timestamps=[start_at] if start_at else "0")
    out = []
    for s in segs:
        d = {"start": round(s.start, 1), "end": round(s.end, 1), "text": s.text.strip()}
        out.append(d)
        if on_segment:
            on_segment(d)
    return out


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

        transcribe(str(db.file_path(f["id"])), start_at, on_seg)
        cp["finished"] = True
    lines = [f"[{_ts(s['start'])}] {s['text']}" for s in cp["segments"]]
    transcript = "\n".join(lines)
    progress("กำลังสรุป")
    return summarize_and_save(user, f["name"], transcript)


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
