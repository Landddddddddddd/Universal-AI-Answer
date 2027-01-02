"""逐块耗时归因诊断（只读，不改生产代码）。

目的：把整卷墙钟时间拆到 13 个请求块，直接读取 Ollama 原生响应的
total_duration / load_duration / prompt_eval_duration / eval_duration /
eval_count / prompt_eval_count，回答三个此前未确证的问题：
  1. 长尾慢在哪一块、慢在 prefill 还是 decode？
  2. 块间 options 指纹（num_predict 随 chunk_len 变化）是否触发模型重载或 KV 失效？
  3. 固定 max_tokens 让全卷 options 一致，是否在「逐块指标」层面有真实收益？

不写任何数据库、不改配置文件；仅落盘诊断 JSON。
"""
from __future__ import annotations

import json
import sys
import time
from dataclasses import replace
from datetime import datetime
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from config import load_config
from services import ai_service, speed
from services.prompt import build_messages

REPORTS = Path(__file__).resolve().parents[1] / "reports"


def run_round(client: httpx.Client, cfg, qs: list[dict], label: str) -> dict:
    plan = ai_service._plan_chunks(qs, "exam", cfg)
    rows = []
    for idx, (chunk, ccfg) in enumerate(plan):
        messages = build_messages(
            chunk, "exam", {}, compact=ccfg.compact_prompt,
            compact_answer_format=ccfg.compact_answer_format,
        )
        opts = ai_service._native_options(ccfg, len(chunk))
        payload = {
            "model": ccfg.model,
            "messages": messages,
            "stream": False,
            "options": opts,
            "keep_alive": ccfg.ollama_keep_alive,
            "format": "json",
        }
        t0 = time.perf_counter()
        resp = client.post(ai_service._native_base(ccfg) + "/api/chat",
                           json=payload, timeout=ccfg.request_timeout)
        wall_ms = round((time.perf_counter() - t0) * 1000, 1)
        resp.raise_for_status()
        d = resp.json()
        branch = "text" if ccfg.compact_answer_format is False and getattr(
            ccfg, "hybrid_answer_format", False) else "choice"
        rows.append({
            "idx": idx,
            "branch": branch,
            "n_q": len(chunk),
            "q_ids": [q["question_id"] for q in chunk],
            "num_predict": opts["num_predict"],
            "wall_ms": wall_ms,
            "total_ms": round(d.get("total_duration", 0) / 1e6, 1),
            "load_ms": round(d.get("load_duration", 0) / 1e6, 1),
            "prompt_eval_ms": round(d.get("prompt_eval_duration", 0) / 1e6, 1),
            "eval_ms": round(d.get("eval_duration", 0) / 1e6, 1),
            "prompt_eval_count": d.get("prompt_eval_count", 0),
            "eval_count": d.get("eval_count", 0),
        })
    return {
        "label": label,
        "config": {
            "model": cfg.model, "max_tokens": cfg.max_tokens,
            "chunk_size": cfg.chunk_size, "num_ctx": cfg.num_ctx,
            "hybrid_answer_format": getattr(cfg, "hybrid_answer_format", False),
            "ollama_keep_alive": cfg.ollama_keep_alive,
        },
        "chunks": len(rows),
        "wall_ms_sum": round(sum(r["wall_ms"] for r in rows), 1),
        "prompt_eval_ms_sum": round(sum(r["prompt_eval_ms"] for r in rows), 1),
        "eval_ms_sum": round(sum(r["eval_ms"] for r in rows), 1),
        "load_ms_sum": round(sum(r["load_ms"] for r in rows), 1),
        "eval_count_sum": sum(r["eval_count"] for r in rows),
        "rows": rows,
    }


def warmup(client: httpx.Client, cfg, qs: list[dict]) -> float:
    t0 = time.perf_counter()
    wq = speed.warmup_questions(cfg, qs)
    for chunk, ccfg in ai_service._plan_chunks(wq, "exam", cfg):
        messages = build_messages(
            chunk, "exam", {}, compact=ccfg.compact_prompt,
            compact_answer_format=ccfg.compact_answer_format,
        )
        payload = {
            "model": ccfg.model, "messages": messages, "stream": False,
            "options": ai_service._native_options(ccfg, len(chunk)),
            "keep_alive": ccfg.ollama_keep_alive, "format": "json",
        }
        client.post(ai_service._native_base(ccfg) + "/api/chat",
                    json=payload, timeout=ccfg.request_timeout).raise_for_status()
    return round((time.perf_counter() - t0) * 1000, 1)


def main():
    base_cfg = load_config()
    qs = speed.load_questions(60, "volume60")
    out = {
        "measured_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "purpose": "逐块归因：定位长尾来源、验证 num_predict 指纹对 KV cache 的影响",
        "rounds": [],
    }
    with httpx.Client() as client:
        w = warmup(client, base_cfg, qs)
        out["warmup_ms"] = w
        print(f"warmup (3 题 / 双分支): {w} ms")
        for r in range(1, 4):
            res = run_round(client, base_cfg, qs, f"default_round{r}")
            out["rounds"].append(res)
            print(f"[default {r}] wall={res['wall_ms_sum']}ms "
                  f"prefill={res['prompt_eval_ms_sum']}ms "
                  f"decode={res['eval_ms_sum']}ms load={res['load_ms_sum']}ms "
                  f"eval_tokens={res['eval_count_sum']}")
        fixed_cfg = replace(base_cfg, max_tokens=256)
        warmup(client, fixed_cfg, qs)
        for r in range(1, 3):
            res = run_round(client, fixed_cfg, qs, f"fixed256_round{r}")
            out["rounds"].append(res)
            print(f"[fixed256 {r}] wall={res['wall_ms_sum']}ms "
                  f"prefill={res['prompt_eval_ms_sum']}ms "
                  f"decode={res['eval_ms_sum']}ms load={res['load_ms_sum']}ms "
                  f"eval_tokens={res['eval_count_sum']}")

    p = REPORTS / "diag_tail_latency.json"
    p.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"saved: {p}")


if __name__ == "__main__":
    main()
