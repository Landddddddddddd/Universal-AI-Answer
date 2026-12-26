"""整卷验收套件：串行跑多档位/多次 60 题整卷，留痕并给出稳定性统计。

为什么要重复：本会话实测发现本地 3B 模型正确率对分块上下文敏感
（20 题混合样本在不同 chunk 下波动 75%~90%），单次验收 93.33% 距
90% 硬门槛只差 2 道题，必须给出 PASS 率与最差值才能下结论。

设计：
- 严格串行，避免多进程争抢 CPU 污染计时。
- 用 dataclasses.replace 生成临时配置，不调用 save_config，
  因此不会改动用户当前落盘的默认档位。
- 每次结果写 reports/verifications/<name>.json，汇总写
  reports/verification_summary.json；数字全部来自实测，不手写。
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from dataclasses import replace
from pathlib import Path
from statistics import mean

sys.stdout.reconfigure(encoding="utf-8")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from config import load_config
from services import speed

ROOT = Path(__file__).resolve().parents[1]
OUT_DIR = ROOT / "reports" / "verifications"
SUMMARY = ROOT / "reports" / "verification_summary.json"

SLIM_PATCH = {"speed_preset": "slim", "compact_answer_format": True,
              "compact_prompt": True, "use_json_format": True,
              "concurrency": 1, "chunk_size": 5, "num_ctx": 2048}
BALANCED_PATCH = {"speed_preset": "balanced", "compact_answer_format": False,
                  "compact_prompt": True, "use_json_format": True,
                  "concurrency": 1, "chunk_size": 5, "num_ctx": 2048}
HYBRID_PATCH = {"speed_preset": "hybrid", "compact_answer_format": False,
                "hybrid_answer_format": True,
                "compact_prompt": True, "use_json_format": True,
                "concurrency": 1, "chunk_size": 5, "num_ctx": 2048}

# 单次验收约 50~140 秒；顺序把最快的 slim 放前面，便于尽早看到方向。
RUNS: list[tuple[str, dict]] = [
    ("slim_run1", dict(SLIM_PATCH)),
    ("balanced_run1", dict(BALANCED_PATCH)),
    ("balanced_run2", dict(BALANCED_PATCH)),
    ("balanced_run3", dict(BALANCED_PATCH)),
]


def make_runs(only: str | None, repeat: int) -> tuple[list[tuple[str, dict]], str]:
    """按命令行构造验收队列：默认跑混合套件；--only 可只跑某档位 N 次。"""
    if only == "slim":
        return ([(f"slim_fixed_run{i + 1}", dict(SLIM_PATCH))
                 for i in range(repeat)], "verification_summary_slim.json")
    if only == "slim2":
        # 提示词加强版（多选不漏选 / 不漏题 / 简答一句话）复验
        return ([(f"slim_v2_run{i + 1}", dict(SLIM_PATCH))
                 for i in range(repeat)], "verification_summary_slim_v2.json")
    if only == "hybrid":
        # 按题型分流：选择题紧凑格式 + 文本题标准格式
        return ([(f"hybrid_run{i + 1}", dict(HYBRID_PATCH))
                 for i in range(repeat)], "verification_summary_hybrid.json")
    if only == "balanced":
        return ([(f"balanced_run{i + 1}", dict(BALANCED_PATCH))
                 for i in range(repeat)], "verification_summary_balanced.json")
    if only == "final":
        # 加固后复验：紧凑格式解析修复 + 5xx 同块快速重试，两档各跑 repeat 次
        runs = ([(f"slim_fixed_run{i + 1}", dict(SLIM_PATCH))
                 for i in range(repeat)]
                + [(f"balanced_hardened_run{i + 1}", dict(BALANCED_PATCH))
                   for i in range(repeat)])
        return runs, "verification_summary_final.json"
    return RUNS, "verification_summary.json"


def stats(rows: list[dict]) -> dict:
    secs = [r["measured_s"] for r in rows]
    accs = [r["accuracy_percent"] for r in rows]
    passes = sum(1 for r in rows if r["verdict"] == "PASS")
    return {
        "runs": len(rows),
        "pass_count": passes,
        "pass_rate_percent": round(passes / len(rows) * 100, 1),
        "time": {"mean_s": round(mean(secs), 2), "min_s": min(secs),
                 "worst_s": max(secs),
                 "max_margin_s": round(120.0 - max(secs), 2)},
        "accuracy": {"mean_percent": round(mean(accs), 2),
                     "min_percent": min(accs), "max_percent": max(accs)},
        "all_pass": passes == len(rows),
    }


async def main(only: str | None = None, repeat: int = 3):
    cfg = load_config()
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    collected: list[dict] = []
    runs, summary_name = make_runs(only, repeat)
    print(f"验收队列：{len(runs)} 次 -> {[n for n, _ in runs]}", flush=True)

    for name, patch in runs:
        rc = replace(cfg, **patch)   # 不落盘
        print(f"\n>>> {name} 开始（{time.strftime('%H:%M:%S')}）", flush=True)
        t0 = time.perf_counter()
        try:
            v = await speed.verify(rc, 60, "volume60", True, None)
        except Exception as e:
            print(f"!!! {name} 异常：{type(e).__name__}: {e}", flush=True)
            continue
        wall = round(time.perf_counter() - t0, 1)
        sp, ac = v["checks"]["speed"], v["checks"]["accuracy"]
        row = {
            "name": name, "verdict": v["verdict"],
            "measured_s": sp["measured_s"], "margin_s": sp["margin_s"],
            "accuracy_percent": ac["measured_percent"],
            "correct": ac["correct"], "total": ac["total"],
            "throughput_qpm": v["measurement"]["throughput_questions_per_min"],
            "missing": v["measurement"]["missing_answers"],
            "errors": len(v["measurement"]["errors"]),
            "wrong_count": len(v["wrong_questions"]),
            "wrong_questions": v["wrong_questions"],
            "config": v["measurement"]["config"],
            "wall_s_including_warmup": wall,
        }
        collected.append(row)
        (OUT_DIR / f"{name}.json").write_text(
            json.dumps({"row": row, "verify": v}, ensure_ascii=False, indent=2),
            encoding="utf-8")
        print(f"<<< {name}: {row['verdict']} | {row['measured_s']}s "
              f"(余量 {row['margin_s']}s) | {row['accuracy_percent']}% | "
              f"{row['throughput_qpm']} 题/分 | 错题 {row['wrong_count']} | "
              f"缺答 {row['missing']} | 错误 {row['errors']} | 含预热墙钟 {wall}s",
              flush=True)

    by_group: dict[str, list[dict]] = {}
    for r in collected:
        group = ("slim" if r["name"].startswith("slim")
                 else "hybrid" if r["name"].startswith("hybrid")
                 else "balanced")
        by_group.setdefault(group, []).append(r)

    payload = {
        "measured_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "target": {"volume": 60, "seconds": 120.0, "accuracy_percent": 90.0},
        "runs": collected,
        "stability": {k: stats(v) for k, v in by_group.items()},
        "note": "严格串行；每次 verify 内部独立 warmup 隔离冷启动；临时配置不落盘。",
    }
    summary_path = ROOT / "reports" / summary_name
    summary_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print("\n=== 稳定性统计 ===", flush=True)
    print(json.dumps(payload["stability"], ensure_ascii=False, indent=2), flush=True)
    print(f"\n已写入 {summary_path}", flush=True)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="UAA 串行整卷验收套件")
    ap.add_argument("--only", choices=["slim", "slim2", "balanced", "final", "hybrid"],
                    help="只跑指定档位；final = 加固后 slim+balanced；slim2 = 提示词加强版；hybrid = 按题型分流")
    ap.add_argument("--repeat", type=int, default=3, help="--only 模式的重复次数")
    a = ap.parse_args()
    asyncio.run(main(a.only, a.repeat))
