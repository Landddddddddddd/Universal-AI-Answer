"""第二轮预实验：小 chunk 甜点 + KV cache 复用验证。

第一轮（margin_probe.py）发现 chunk 从 5 增到 10 单调变慢，说明「输出长度」主导，
因此反向验证 s2/s3/s4。若块数增加的固定开销能被 KV cache 摊薄，小 chunk
就能同时提速并提升正确率，从而拉开 2 分钟达标余量。

样本：从 60 题真卷按 stride=3 抽 20 题，保证五种题型混合，避免全是单选题的乐观偏差。
"""
from __future__ import annotations

import asyncio
import json
import sys
import time
from dataclasses import replace
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import httpx

from config import load_config
from services import ai_service, evaluator, speed
from services.prompt import build_messages

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "reports" / "chunk_probe2.json"
NATIVE = "http://127.0.0.1:11434"


def mixed_sample() -> list[dict]:
    all60 = speed.load_questions(60, "volume60")
    mix = [dict(all60[i]) for i in range(0, 60, 3)]  # 20 题，跨题型
    for i, q in enumerate(mix):
        q["question_id"] = f"m{i + 1:02d}"
    return mix


def cache_check(msgs: list[dict]) -> list[dict]:
    """连续两次完全相同的请求：若 KV cache 生效，第二次 prompt_eval 应显著下降。"""
    payload = {"model": "qwen2.5:3b", "messages": msgs, "stream": False,
               "format": "json", "keep_alive": "10m",
               "options": {"temperature": 0, "num_predict": 208, "num_ctx": 2048}}
    out = []
    for i in range(3):
        t0 = time.perf_counter()
        with httpx.Client(trust_env=False, timeout=180) as c:
            d = c.post(NATIVE + "/api/chat", json=payload).json()
        out.append({"run": i + 1,
                    "wall_ms": round((time.perf_counter() - t0) * 1000, 1),
                    "prompt_eval_ms": round((d.get("prompt_eval_duration", 0) or 0) / 1e6, 1),
                    "eval_ms": round((d.get("eval_duration", 0) or 0) / 1e6, 1),
                    "eval_tokens": d.get("eval_count", 0)})
    return out


async def one(cfg, chunk_size: int, mix: list[dict]) -> dict:
    rc = replace(cfg, chunk_size=chunk_size, speed_preset="custom")
    # 冷启动隔离：warmup 单独执行，不计入计时
    await ai_service.answer_batch(mix[:2], "exam", {}, rc)
    t0 = time.perf_counter()
    res = await ai_service.answer_batch(mix, "exam", {}, rc)
    elapsed = round(time.perf_counter() - t0, 2)
    sc = evaluator.score(mix, res["answers"])
    return {"chunk_size": chunk_size, "elapsed_s": elapsed,
            "qpm": round(len(mix) / (elapsed / 60), 2) if elapsed else 0,
            "chunks": res.get("chunks"), "missing": sum(
                1 for a in res["answers"] if a.get("status") != "ok"),
            "errors": len(res.get("errors", [])),
            "accuracy": sc["accuracy"], "correct": sc["correct"],
            "by_type": {k: v["accuracy"] for k, v in sc["by_type"].items()}}


async def main():
    cfg = load_config()
    mix = mixed_sample()
    from collections import Counter
    print("混合样本题型:", dict(Counter(q["type"] for q in mix)), flush=True)

    print("\n=== 0. KV cache 复用验证（同一请求连跑 3 次）===", flush=True)
    msgs = build_messages(mix[:5], "exam", {}, compact=True)
    cc = cache_check(msgs)
    for r in cc:
        print("  " + json.dumps(r, ensure_ascii=False), flush=True)

    print("\n=== 1. 小 chunk 扫描（20 题混合卷）===", flush=True)
    rows = []
    for s in (2, 3, 4, 5):
        r = await one(cfg, s, mix)
        rows.append(r)
        print("  " + json.dumps(r, ensure_ascii=False), flush=True)

    payload = {"measured_at": time.strftime("%Y-%m-%d %H:%M:%S"),
               "sample": {"volume": len(mix),
                          "types": dict(Counter(q["type"] for q in mix))},
               "kv_cache": cc, "chunk_sweep": rows}
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n已写入 {OUT}", flush=True)


if __name__ == "__main__":
    asyncio.run(main())
