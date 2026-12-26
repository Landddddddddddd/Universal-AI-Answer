"""余量优化预实验：先量化杠杆方向，再决定是否值得跑 60 题整卷。

三组控制变量实验（严格串行，避免 CPU 争抢污染计时）：
  1. 判断题偏差：当前 compact 提示词 vs 追加「按事实判断」修正，比较 10 道判断题正确率。
  2. CPU 线程数：同一批 5 题，测 num_thread=0/4/8/16 的 decode token/s 与墙钟。
  3. chunk 甜点：10 题快卷，测 chunk_size=5/6/7/8/10 的用时与正确率。

输出 reports/margin_probe.json，只做探测不改任何落盘配置。
"""
from __future__ import annotations

import asyncio
import json
import sys
import time
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import httpx

from config import load_config
from services import ai_service, evaluator, speed
from services.prompt import EXAM_COMPACT_SYSTEM, build_messages

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "reports" / "margin_probe.json"
NATIVE = "http://127.0.0.1:11434"
MODEL = "qwen2.5:3b"

BIAS_HINT = (
    "\n判断题务必按事实判断：题干表述与客观事实相符就选「正确」，"
    "与事实不符才选「错误」；不要因为题干带「判断」字样就默认选「错误」。"
)


def call_native(messages: list[dict], options: dict) -> tuple[dict, float]:
    payload = {
        "model": MODEL, "messages": messages, "stream": False,
        "format": "json", "options": options, "keep_alive": "10m",
    }
    t0 = time.perf_counter()
    with httpx.Client(trust_env=False, timeout=180) as c:
        r = c.post(NATIVE + "/api/chat", json=payload)
        r.raise_for_status()
        data = r.json()
    return data, round((time.perf_counter() - t0) * 1000, 1)


def score_from(content: str, questions: list[dict]) -> dict:
    ans = ai_service._normalize_answers(ai_service._extract_json(content), questions)
    return evaluator.score(questions, ans)


def probe_true_false(tf: list[dict]) -> dict:
    msgs = build_messages(tf, "exam", {}, compact=True)
    base_opts = {"temperature": 0, "num_predict": max(64, len(tf) * 32 + 48),
                 "num_ctx": 2048}

    d0, ms0 = call_native(msgs, base_opts)
    c0 = d0.get("message", {}).get("content", "")
    s0 = score_from(c0, tf)

    biased = [{"role": "system", "content": EXAM_COMPACT_SYSTEM + BIAS_HINT}, msgs[1]]
    d1, ms1 = call_native(biased, base_opts)
    c1 = d1.get("message", {}).get("content", "")
    s1 = score_from(c1, tf)

    return {
        "questions": len(tf),
        "baseline": {"correct": s0["correct"], "accuracy": s0["accuracy"],
                     "wall_ms": ms0, "wrong": [r["question_id"] for r in s0["details"] if not r["correct"]]},
        "bias_hint": {"correct": s1["correct"], "accuracy": s1["accuracy"],
                      "wall_ms": ms1, "wrong": [r["question_id"] for r in s1["details"] if not r["correct"]]},
        "delta": s1["correct"] - s0["correct"],
    }


def probe_threads(sample: list[dict]) -> list[dict]:
    qs = sample[:5]
    msgs = build_messages(qs, "exam", {}, compact=True)
    out = []
    for nt in (0, 4, 8, 16):
        opts = {"temperature": 0, "num_predict": max(64, len(qs) * 32 + 48),
                "num_ctx": 2048}
        if nt:
            opts["num_thread"] = nt
        try:
            d, wall = call_native(msgs, opts)
            ev = d.get("eval_duration", 0) or 0          # 纳秒
            ec = d.get("eval_count", 0) or 0
            pe = d.get("prompt_eval_duration", 0) or 0
            tps = round(ec / (ev / 1e9), 2) if ev else 0
            out.append({"num_thread": nt or "(default)", "wall_ms": wall,
                        "eval_tokens": ec, "decode_tok_s": tps,
                        "prompt_eval_ms": round(pe / 1e6, 1),
                        "eval_ms": round(ev / 1e6, 1)})
        except Exception as e:
            out.append({"num_thread": nt or "(default)", "error": str(e)})
    return out


async def probe_chunks(cfg) -> list[dict]:
    out = []
    for s in (5, 6, 7, 8, 10):
        try:
            b = await speed.run_benchmark(cfg, 10, "sample", True, {"chunk_size": s})
            sc = evaluator.score(speed.load_questions(10, "sample"), b["answers"])
            out.append({"chunk_size": s, "elapsed_s": b["elapsed_s"],
                        "qpm": b["throughput_questions_per_min"],
                        "chunks": b["chunks"], "missing": b["missing_answers"],
                        "accuracy": sc["accuracy"], "errors": len(b["errors"])})
        except Exception as e:
            out.append({"chunk_size": s, "error": f"{type(e).__name__}: {e}"})
    return out


async def main():
    cfg = load_config()
    all60 = speed.load_questions(60, "volume60")
    tf = [q for q in all60 if q["type"] == "true_false"]
    sample = speed.load_questions(25, "sample")

    print("=== 0. 全局预热（模型加载 / KV cache）===", flush=True)
    warm_msgs = build_messages(sample[:2], "exam", {}, compact=True)
    call_native(warm_msgs, {"temperature": 0, "num_predict": 128, "num_ctx": 2048})
    print("预热完成\n", flush=True)

    print("=== 1. 判断题偏差专项（10 题）===", flush=True)
    r1 = probe_true_false(tf)
    print(json.dumps(r1, ensure_ascii=False), flush=True)
    print()

    print("=== 2. CPU 线程数探测（5 题，同一批）===", flush=True)
    r2 = probe_threads(sample)
    for row in r2:
        print("  " + json.dumps(row, ensure_ascii=False), flush=True)
    print()

    print("=== 3. chunk 甜点探测（10 题快卷）===", flush=True)
    r3 = await probe_chunks(cfg)
    for row in r3:
        print("  " + json.dumps(row, ensure_ascii=False), flush=True)

    payload = {"measured_at": time.strftime("%Y-%m-%d %H:%M:%S"),
               "true_false_bias": r1, "num_thread": r2, "chunk_sweep": r3}
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n已写入 {OUT}", flush=True)


if __name__ == "__main__":
    asyncio.run(main())
