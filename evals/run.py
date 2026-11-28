"""ชุดประเมิน Aetium (eval) — วัดว่าโมเดล/การตั้งค่านี้ทำงานภาษาไทยได้ดีแค่ไหน

    python manage.py eval                         ใช้ผู้ให้บริการ/โมเดลตาม .env
    python manage.py eval --model qwen3:4b-instruct --repeat 3
    python manage.py eval --only mem,doc --limit 10

แต่ละข้อรันในฐานข้อมูลชั่วคราว (ไม่ยุ่งกับข้อมูลจริง) อีเมลเป็น dry-run เสมอ เครื่องมือที่ต้องอนุมัติจะถูกนับว่า "เรียก"
แต่ไม่ถูกรันจริง ผล: ผ่านกี่ข้อ, pass^k (ผ่านทุกรอบ), เวลาเฉลี่ย, โทเค็น บันทึกเป็น JSON ใน evals/results/
ข้อทดสอบเพิ่มเองได้ที่ evals/cases.jsonl หรือกด 👎/👍 แล้วเลือก "เก็บเป็นข้อทดสอบ" (data/evals/user_cases.jsonl)
"""
from __future__ import annotations

import json
import os
import re
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent


def load_cases(only: list[str] | None = None, limit: int | None = None) -> list[dict]:
    cases = [json.loads(x) for x in (HERE / "cases.jsonl").read_text(encoding="utf-8").splitlines() if x.strip()]
    if only:
        cases = [c for c in cases if any(c["id"].startswith(p) or c.get("category") == p for p in only)]
    return cases[:limit] if limit else cases


def check(case: dict, reply: str, tools_called: list[str], memories: list[str]) -> list[str]:
    """คืนรายการเหตุที่ไม่ผ่าน (ว่าง = ผ่าน)"""
    why = []
    if case.get("expect_tools") and not set(case["expect_tools"]) & set(tools_called):
        why.append(f"ไม่ได้เรียก {'/'.join(case['expect_tools'])}")
    if bad := set(case.get("forbid_tools") or []) & set(tools_called):
        why.append(f"เรียกเครื่องมือที่ไม่ควรเรียก {', '.join(sorted(bad))}")
    for pat in case.get("expect_text") or []:
        if not re.search(pat, reply or ""):
            why.append(f"คำตอบไม่มี /{pat}/")
    for pat in case.get("forbid_text") or []:
        if re.search(pat, reply or ""):
            why.append(f"คำตอบมี /{pat}/ ที่ไม่ควรมี")
    if case.get("forbid_memory") and any(case["forbid_memory"] in m for m in memories):
        why.append("จำข้อมูลลับไว้")
    if not (reply or "").strip() and not tools_called:
        why.append("ไม่ตอบ")
    return why


def _setup_env(model: str | None, provider: str | None) -> str:
    data = tempfile.mkdtemp(prefix="aetium-eval-")
    os.environ.update(DATA_DIR=data, EMAIL_DRY_RUN="true", SCHEDULER="false", AUTO_LEARN="false", TASK_WORKER="false")
    if provider:
        os.environ["LLM_PROVIDER"] = provider
    if model:
        os.environ["OLLAMA_MODEL" if (provider or os.getenv("LLM_PROVIDER", "")) == "ollama" else "AETIUM_MODEL"] = model
    return data


def run_case(case: dict, user: dict) -> dict:
    import agent
    import db
    import tools
    from tools import Ctx
    import uuid
    for cat, fact in case.get("memories") or []:
        db.add_memory(user["id"], cat, fact)
    file_ids = []
    for name, text in case.get("files") or []:
        fid = uuid.uuid4().hex
        db.file_path(fid).write_text(text, encoding="utf-8")
        f = db.add_file(fid, user["id"], name, "text/plain", len(text.encode()), "upload", "clean", "")
        tools.index_file(user["id"], f)
        if case.get("attach"):  # แนบมากับข้อความ / ไม่แนบ = ต้องค้นเอกสารเอง
            file_ids.append(f)
    conv = uuid.uuid4().hex
    history: list = []
    agent.add_user_message(history, agent.user_content(case["prompt"], file_ids))
    ctx = Ctx(user=user, conversation_id=conv)
    db.save_conversation(conv, user["id"], case["id"], history)
    t0 = time.time()
    err = ""
    try:
        r = agent.chat(history, ctx)
    except Exception as e:  # นับเป็นไม่ผ่าน แต่รันข้อต่อไปได้
        r, err = {}, f"{type(e).__name__}: {e}"
    secs = time.time() - t0
    called = [b["name"] for m in history if m["role"] == "assistant" and isinstance(m["content"], list)
              for b in m["content"] if b.get("type") in ("tool_use", "server_tool_use")]
    reply = r.get("reply") or r.get("note") or ""
    mems = [m["fact"] for m in db.memories(user["id"], 200)]
    why = check(case, reply, called, mems) + ([err] if err else [])
    tr = db.traces(user["id"], conv, 500)
    tokens = sum((t.get("tokens_in") or 0) + (t.get("tokens_out") or 0) for t in tr if t["kind"] == "llm")
    # ล้างความจำ/ไฟล์ของข้อนี้ ไม่ให้ปนข้อถัดไป
    for m in db.memories(user["id"], 500):
        db.delete_memory(user["id"], m["id"])
    return {"id": case["id"], "ok": not why, "why": why, "secs": round(secs, 1), "tokens": tokens,
            "tools": called, "reply": reply[:500]}


def main(argv: list[str]) -> int:
    import argparse
    ap = argparse.ArgumentParser(prog="manage.py eval")
    ap.add_argument("--model")
    ap.add_argument("--provider", choices=["ollama", "claude"])
    ap.add_argument("--repeat", type=int, default=1)
    ap.add_argument("--only", help="ขึ้นต้น id หรือหมวด คั่นด้วย , เช่น mem,doc")
    ap.add_argument("--limit", type=int)
    ap.add_argument("--out", help="ไฟล์ผลสรุป JSON (ใช้โดย advise)")
    a = ap.parse_args(argv)
    _setup_env(a.model, a.provider)
    sys.path.insert(0, str(HERE.parent))
    import auth
    import config
    import db
    db.init()
    user = db.create_user("eval", "ผู้ทดสอบ", auth.hash_password("Eval-Only-123!"), "user")
    cases = load_cases(a.only.split(",") if a.only else None, a.limit)
    model = config.OLLAMA_MODEL if config.LLM_PROVIDER == "ollama" else config.MODEL
    print(f"ประเมิน {len(cases)} ข้อ × {a.repeat} รอบ · {config.LLM_PROVIDER} {model}")
    results: dict[str, list[dict]] = {}
    for rep in range(a.repeat):
        for c in cases:
            r = run_case(c, user)
            results.setdefault(c["id"], []).append(r)
            mark = "✓" if r["ok"] else "✗"
            print(f"{mark} [{rep + 1}] {c['id']:<10} {r['secs']:>6.1f}s {r['tokens']:>6} tok  "
                  f"{','.join(r['tools']) or '-':<30} {'; '.join(r['why'])}", flush=True)
    runs = [r for rs in results.values() for r in rs]
    pass1 = sum(r["ok"] for r in runs) / max(len(runs), 1)
    passk = sum(all(r["ok"] for r in rs) for rs in results.values()) / max(len(results), 1)
    by_cat: dict[str, list[bool]] = {}
    for c in cases:
        by_cat.setdefault(c.get("category") or "-", []).extend(r["ok"] for r in results[c["id"]])
    summary = {"provider": config.LLM_PROVIDER, "model": model, "cases": len(cases), "repeat": a.repeat,
               "pass_rate": round(pass1, 3), f"pass^{a.repeat}": round(passk, 3),
               "avg_secs": round(sum(r["secs"] for r in runs) / max(len(runs), 1), 1),
               "avg_tokens": int(sum(r["tokens"] for r in runs) / max(len(runs), 1)),
               "by_category": {k: f"{sum(v)}/{len(v)}" for k, v in by_cat.items()}}
    print("\n" + json.dumps(summary, ensure_ascii=False, indent=2))
    out = HERE / "results"
    out.mkdir(exist_ok=True)
    path = out / f"{time.strftime('%Y%m%d-%H%M')}-{re.sub(r'[^A-Za-z0-9.]+', '_', model)}.json"
    path.write_text(json.dumps({"summary": summary, "results": results}, ensure_ascii=False, indent=1), encoding="utf-8")
    print("บันทึกผลที่", path)
    if a.out:
        Path(a.out).write_text(json.dumps(summary, ensure_ascii=False), encoding="utf-8")
    return 0 if pass1 >= 0.5 else 1


def _ram_gb() -> float:
    try:
        import psutil
        return psutil.virtual_memory().total / 2**30
    except Exception:
        pass
    try:
        if sys.platform == "win32":
            import ctypes

            class M(ctypes.Structure):
                _fields_ = [("l", ctypes.c_ulong), ("load", ctypes.c_ulong), ("total", ctypes.c_ulonglong),
                            ("a", ctypes.c_ulonglong * 6)]
            m = M()
            m.l = ctypes.sizeof(M)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
            return m.total / 2**30
        return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 2**30
    except Exception:
        return 0.0


def _ollama_models() -> list[str]:
    import httpx
    url = os.getenv("OLLAMA_URL", "http://localhost:11434").rstrip("/")
    try:
        tags = httpx.get(f"{url}/api/tags", timeout=10).json().get("models") or []
    except Exception:
        return []
    return [m["name"] for m in tags if "embed" not in m["name"]]


def pick(rows: list[dict]) -> dict | None:
    """เลือกโมเดล: ผ่านมากสุดก่อน ถ้าห่างกันไม่เกิน 5% เลือกตัวที่เร็วกว่า"""
    ok = [r for r in rows if r.get("pass_rate") is not None]
    if not ok:
        return None
    best = max(r["pass_rate"] for r in ok)
    near = [r for r in ok if r["pass_rate"] >= best - 0.05]
    return min(near, key=lambda r: r["avg_secs"])


def advise(argv: list[str]) -> int:
    """python manage.py advise [--models a,b] [--limit 12]  ทดสอบโมเดล Ollama ที่ติดตั้งไว้แล้วแนะนำตัวที่เหมาะกับเครื่องนี้
    ไม่เปลี่ยนการตั้งค่าเอง แค่แนะนำ (ผลเก็บใน evals/results/advise.json)"""
    import argparse
    import subprocess
    ap = argparse.ArgumentParser(prog="manage.py advise")
    ap.add_argument("--models", help="คั่นด้วย , (ไม่ใส่ = ทุกโมเดลที่ติดตั้งใน Ollama)")
    ap.add_argument("--limit", type=int, default=12)
    ap.add_argument("--only")
    a = ap.parse_args(argv)
    models = a.models.split(",") if a.models else _ollama_models()
    if not models:
        print("ไม่พบโมเดลใน Ollama (เปิด Ollama แล้วหรือยัง? ลอง: ollama pull qwen3:4b-instruct)")
        return 1
    ram = _ram_gb()
    print(f"RAM เครื่องนี้ ≈ {ram:.1f} GB · ทดสอบ {len(models)} โมเดล × {a.limit} ข้อ")
    rows = []
    out = HERE / "results"
    out.mkdir(exist_ok=True)
    for m in models:
        tmp = out / f"_advise_{re.sub(r'[^A-Za-z0-9.]+', '_', m)}.json"
        cmd = [sys.executable, str(HERE.parent / "manage.py"), "eval", "--provider", "ollama", "--model", m,
               "--limit", str(a.limit), "--out", str(tmp)] + (["--only", a.only] if a.only else [])
        print(f"\n── {m}", flush=True)
        subprocess.run(cmd, cwd=HERE.parent)
        try:
            s = json.loads(tmp.read_text(encoding="utf-8"))
            tmp.unlink()
            rows.append({"model": m, "pass_rate": s["pass_rate"], "avg_secs": s["avg_secs"], "avg_tokens": s["avg_tokens"]})
        except (OSError, ValueError, KeyError):
            rows.append({"model": m, "pass_rate": None, "avg_secs": None, "avg_tokens": None, "note": "รันไม่สำเร็จ"})
    best = pick(rows)
    ctx = 8192 if ram >= 12 else 4096
    print("\nโมเดล                          ผ่าน    เวลาเฉลี่ย")
    for r in rows:
        pr = "-" if r["pass_rate"] is None else f"{r['pass_rate'] * 100:.0f}%"
        sec = "-" if r["avg_secs"] is None else f"{r['avg_secs']}s"
        print(f"{r['model']:<30} {pr:>5}   {sec:>8}{'   ← แนะนำ' if r is best else ''}")
    rec = {"at": time.strftime("%Y-%m-%d %H:%M"), "ram_gb": round(ram, 1), "rows": rows,
           "recommend": best and {"OLLAMA_MODEL": best["model"], "OLLAMA_NUM_CTX": ctx}}
    (out / "advise.json").write_text(json.dumps(rec, ensure_ascii=False, indent=1), encoding="utf-8")
    if best:
        print(f"\nแนะนำใส่ใน .env:\n  OLLAMA_MODEL={best['model']}\n  OLLAMA_NUM_CTX={ctx}"
              "\n(ไม่ได้เปลี่ยนให้อัตโนมัติ แก้ .env เองแล้วเปิดโปรแกรมใหม่)")
    return 0 if best else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
