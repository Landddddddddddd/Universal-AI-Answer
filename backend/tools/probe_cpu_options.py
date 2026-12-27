"""CPU 推理参数受控探针（不改变生产代码与配置）。

固定生产 hybrid 提示词与题目块，对 num_thread / num_batch / num_ctx 做单变量对照，
读取 Ollama /api/chat 返回的 eval_duration 与 prompt_eval_duration，排除整卷噪声。

用法（backend 目录，后端已启动并完成启动预热）：
    python tools/probe_cpu_options.py
"""
from __future__ import annotations

import json
import statistics
import sys
import time
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from config import load_config
from services import ai_service, speed
from services.prompt import build_messages

OLLAMA = "http://127.0.0.1:11434"
REPEATS = 2

# 单变量对照：基线 + 线程数 + batch + ctx
VARIANTS = [
    ("baseline", {}),
    ("thread=4", {"num_thread": 4}),
    ("thread=8", {"num_thread": 8}),
    ("thread=12", {"num_thread": 12}),
    ("thread=16", {"num_thread": 16}),
    ("batch=128", {"num_batch": 128}),
    ("batch=256", {"num_batch": 256}),
    ("batch=512", {"num_batch": 512}),
    ("ctx=1024", {"num_ctx": 1024}),
    ("ctx=1536", {"num_ctx": 1536}),
]


def pick_chunks(cfg):
    qs = speed.load_questions(60, "volume60")
    plans = ai_service._plan_chunks(qs, "exam", cfg)
    choice = next((c for c, cc in plans if cc.compact_answer_format), None)
    text = next((c for c, cc in plans if not cc.compact_answer_format), None)
    return {
        "choice": (build_messages(choice, "exam", {}, compact=True, compact_answer_format=True),
                   ai_service._native_options(cfg, len(choice))),
        "text": (build_messages(text, "exam", {}, compact=True, compact_answer_format=False),
                 ai_service._native_options(cfg, len(text))),
    }


def call_once(client: httpx.Client, model: str, messages: list[dict],
              opts: dict) -> dict:
    payload = {
        "model": model,
        "messages": messages,
        "format": "json",
        "stream": False,
        "options": opts,
        "keep_alive": "60m",
    }
    t = time.perf_counter()
    r = client.post(f"{OLLAMA}/api/chat", json=payload, timeout=240)
    wall = round((time.perf_counter() - t) * 1000, 1)
    r.raise_for_status()
    d = r.json()
    return {
        "wall_ms": wall,
        "total_ms": round(d.get("total_duration", 0) / 1e6, 1),
        "prompt_ms": round(d.get("prompt_eval_duration", 0) / 1e6, 1),
        "eval_ms": round(d.get("eval_duration", 0) / 1e6, 1),
        "eval_count": d.get("eval_count", 0),
        "prompt_count": d.get("prompt_eval_count", 0),
        "sample": d.get("message", {}).get("content", "")[:120],
    }


def main():
    cfg = load_config()
    chunks = pick_chunks(cfg)
    print(f"模型：{cfg.model} | keep_alive={cfg.ollama_keep_alive} | 重复 {REPEATS} 次/配置", flush=True)
    results = []
    with httpx.Client() as client:
        # 先做一次基线预热，确保模型驻留
        call_once(client, cfg.model, *chunks["choice"])
        for name, override in VARIANTS:
            row = {"variant": name, "override": override, "branches": {}}
            for branch, (messages, base_opts) in chunks.items():
                opts = dict(base_opts)
                opts.update(override)
                runs = [call_once(client, cfg.model, messages, opts) for _ in range(REPEATS)]
                row["branches"][branch] = {
                    "wall_ms_mean": round(statistics.mean(x["wall_ms"] for x in runs), 1),
                    "eval_ms_mean": round(statistics.mean(x["eval_ms"] for x in runs), 1),
                    "prompt_ms_mean": round(statistics.mean(x["prompt_ms"] for x in runs), 1),
                    "eval_count": runs[0]["eval_count"],
                    "prompt_count": runs[0]["prompt_count"],
                    "runs": runs,
                }
            c = row["branches"]["choice"]
            t = row["branches"]["text"]
            print(f"{name:12s} | choice wall {c['wall_ms_mean']:7.1f}ms (eval {c['eval_ms_mean']:7.1f}, prefill {c['prompt_ms_mean']:6.1f})"
                  f" | text wall {t['wall_ms_mean']:7.1f}ms (eval {t['eval_ms_mean']:7.1f}, prefill {t['prompt_ms_mean']:6.1f})",
                  flush=True)
            results.append(row)
    out = Path(__file__).resolve().parents[1] / "reports" / "probe_cpu_options.json"
    out.write_text(json.dumps({
        "model": cfg.model,
        "keep_alive": cfg.ollama_keep_alive,
        "repeats": REPEATS,
        "baseline_options": chunks["choice"][1],
        "results": results,
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n落盘：{out}", flush=True)


if __name__ == "__main__":
    main()
