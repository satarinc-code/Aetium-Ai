"""ส่ง traces ออกตามมาตรฐาน OpenTelemetry (OTLP/HTTP JSON) + รายงานคอขวดความเร็ว

ตั้ง OTEL_EXPORTER_OTLP_ENDPOINT=http://localhost:4318 (Jaeger, Langfuse, Arize Phoenix, Grafana Tempo ฯลฯ)
ไม่ต้องติดตั้งไลบรารี OpenTelemetry เพิ่ม (ส่ง JSON เองเป็นชุดทุก 5 วินาที) ข้อความถูกปิดบังความลับก่อนส่งแล้ว
"""
from __future__ import annotations

import logging
import os
import queue
import threading
import time

import httpx

import config

log = logging.getLogger("aetium.otel")
_q: "queue.Queue[dict]" = queue.Queue(maxsize=5000)
_started = False


def _attr(k: str, v) -> dict:
    if isinstance(v, bool):
        return {"key": k, "value": {"boolValue": v}}
    if isinstance(v, int):
        return {"key": k, "value": {"intValue": str(v)}}
    return {"key": k, "value": {"stringValue": str(v)[:2000]}}


def export(uid: int, conv_id: str, kind: str, name: str, inp: str, out: str, ms: int, tin: int, tout: int, error: bool) -> None:
    if not config.OTEL_ENDPOINT:
        return
    _start()
    end = time.time_ns()
    trace_id = (conv_id or os.urandom(16).hex()).replace("-", "")[:32].ljust(32, "0")
    span = {"traceId": trace_id, "spanId": os.urandom(8).hex(), "name": f"{kind}:{name}",
            "kind": 3 if kind == "llm" else 1, "startTimeUnixNano": str(end - ms * 1_000_000), "endTimeUnixNano": str(end),
            "attributes": [_attr("aetium.kind", kind), _attr("aetium.user_id", uid),
                           _attr("gen_ai.usage.input_tokens", tin), _attr("gen_ai.usage.output_tokens", tout),
                           _attr("input", inp[:1000]), _attr("output", out[:1000])],
            "status": {"code": 2 if error else 1}}
    if kind == "llm":
        span["attributes"].append(_attr("gen_ai.request.model", name))
    try:
        _q.put_nowait(span)
    except queue.Full:
        pass


def _flush() -> None:
    spans = []
    while not _q.empty() and len(spans) < 500:
        spans.append(_q.get_nowait())
    if not spans:
        return
    body = {"resourceSpans": [{"resource": {"attributes": [_attr("service.name", "aetium")]},
                               "scopeSpans": [{"scope": {"name": "aetium"}, "spans": spans}]}]}
    try:
        httpx.post(f"{config.OTEL_ENDPOINT}/v1/traces", json=body, timeout=10)
    except httpx.HTTPError as e:
        log.info("otel export failed: %s", e)


def _start() -> None:
    global _started
    if _started:
        return
    _started = True

    def loop():
        while True:
            time.sleep(5)
            _flush()
    threading.Thread(target=loop, daemon=True, name="aetium-otel").start()


def latency_report(traces: list[dict]) -> dict:
    """เวลาหมดไปกับอะไร: โมเดล / ค้นเว็บ / เครื่องมืออื่น  พร้อม p50/p95 ต่อรายการ"""
    groups: dict[str, list[int]] = {}
    for t in traces:
        key = "โมเดล AI" if t["kind"] == "llm" else ("ค้น/อ่านเว็บ" if t["name"] in ("search_web", "read_webpage")
                                                    else f"เครื่องมือ: {t['name']}")
        groups.setdefault(key, []).append(int(t.get("ms") or 0))
    total = sum(sum(v) for v in groups.values()) or 1
    rows = []
    for k, v in groups.items():
        v = sorted(v)
        rows.append({"name": k, "count": len(v), "total_ms": sum(v), "share": round(sum(v) * 100 / total, 1),
                     "p50_ms": v[len(v) // 2], "p95_ms": v[min(len(v) - 1, int(len(v) * 0.95))]})
    rows.sort(key=lambda r: -r["total_ms"])
    tip = ""
    if rows and rows[0]["name"] == "โมเดล AI" and rows[0]["share"] > 70:
        tip = "เวลาส่วนใหญ่อยู่ที่โมเดล: ลองลด OLLAMA_NUM_CTX, ใช้โมเดลเล็กลง หรือรัน python manage.py advise"
    elif rows and rows[0]["name"] == "ค้น/อ่านเว็บ":
        tip = "เวลาส่วนใหญ่อยู่ที่การค้น/อ่านเว็บ: ลองตั้ง SEARCH_ENGINE=searxng ในเครื่อง หรือลด READ_LIMIT"
    return {"rows": rows, "total_ms": total, "tip": tip}
