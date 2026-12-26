"""UAA 速度达标 CLI：可复现的网格扫描与整卷验收。

用法（在 backend/ 目录下）：
  python bench.py --grid                     参数矩阵扫描（默认 25 题快速卷）
  python bench.py --verify                   60 题整卷验收（当前配置）
  python bench.py --preset turbo --verify    应用档位后整卷验收
  python bench.py --grid --volume 25 --score 扫描同时记录正确率
  python bench.py --report                   仅把上次结果重渲染为 Markdown

产物：
  backend/reports/speed_matrix.json   结构化实测数据
  docs/speed/REPORT.md               可读报告
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import platform
import subprocess
import sys
import time
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
sys.path.insert(0, str(Path(__file__).resolve().parent))

from config import load_config, save_config                    # noqa: E402
from services import evaluator, speed                          # noqa: E402

ROOT = Path(__file__).resolve().parent
REPORTS = ROOT / "reports"
DOCS = ROOT.parent / "docs" / "speed"
MATRIX = REPORTS / "speed_matrix.json"

BASE = dict(compact_prompt=True, compact_answer_format=False,
            hybrid_answer_format=False,
            use_json_format=True, use_native_api=True,
            num_ctx=2048, max_tokens=0, concurrency=1, chunk_size=5)

GRID: list[tuple[str, dict]] = [
    ("A_quality_完整提示词", dict(compact_prompt=False, use_json_format=False,
                                 num_ctx=4096, concurrency=2, chunk_size=5)),
    ("B_balanced_c1_s5", dict(BASE)),
    ("C_turbo_c1_s10", dict(BASE, chunk_size=10)),
    ("D_turbo_c1_s15", dict(BASE, chunk_size=15)),
    ("E_balanced_c2_s5", dict(BASE, concurrency=2)),
    ("F_balanced_c4_s5", dict(BASE, concurrency=4)),
    ("G_balanced_ctx1024", dict(BASE, num_ctx=1024)),
    ("H_balanced_无format_json", dict(BASE, use_json_format=False)),
]


def environment() -> dict:
    gpu = "无 NVIDIA GPU（纯 CPU 推理）"
    try:
        r = subprocess.run(["nvidia-smi", "--query-gpu=name", "--format=csv,noheader"],
                           capture_output=True, text=True, timeout=5)
        if r.returncode == 0 and r.stdout.strip():
            gpu = r.stdout.strip().splitlines()[0]
    except Exception:
        pass
    return {
        "os": platform.platform(), "cpu": platform.processor() or "unknown",
        "logical_cores": os.cpu_count(), "gpu": gpu,
        "python": platform.python_version(),
        "measured_at": time.strftime("%Y-%m-%d %H:%M:%S"),
    }


async def run_one(cfg, label: str, overrides: dict, volume: int,
                  source: str, warmup: bool, score_it: bool) -> dict:
    t0 = time.perf_counter()
    try:
        bench = await speed.run_benchmark(cfg, volume, source, warmup, overrides)
    except Exception as e:
        return {"label": label, "error": f"{type(e).__name__}: {e}",
                "wall_s": round(time.perf_counter() - t0, 1)}
    row = {
        "label": label,
        "volume": bench["volume"],
        "elapsed_s": bench["elapsed_s"],
        "qpm": bench["throughput_questions_per_min"],
        "seconds_per_question": bench["seconds_per_question"],
        "chunks": bench["chunks"],
        "missing_answers": bench["missing_answers"],
        "error_count": len(bench["errors"]),
        "warmup_ms_excluded": bench["warmup_ms_excluded"],
        "config": bench["config"],
    }
    if score_it:
        qs = speed.load_questions(bench["volume"], source)
        s = evaluator.score(qs, bench["answers"])
        row["accuracy"] = s["accuracy"]
        row["correct"] = s["correct"]
        row["by_type"] = s["by_type"]
    return row


def render_markdown(payload: dict) -> str:
    env = payload.get("environment", {})
    rows = payload.get("grid", [])
    ver = payload.get("verify")
    L = []
    L.append("# UAA 速度达标实测报告")
    L.append("")
    L.append(f"- 生成时间：{env.get('measured_at', '-')}")
    L.append(f"- 环境：{env.get('os', '-')} / {env.get('cpu', '-')} / {env.get('logical_cores', '-')} 逻辑核 / {env.get('gpu', '-')}")
    L.append(f"- 模型：{payload.get('model', '-')} ｜ 矩阵题源：{payload.get('source', '-')}（25 题快速卷）｜ 验收题源：volume60.json（60 题整卷）")
    L.append("")
    L.append("## 一、目标换算")
    t = payload.get("target", {})
    L.append("")
    L.append(f"题量 **{t.get('volume_questions','-')}** 题 / 目标 **{t.get('target_seconds','-')}** 秒 "
             f"→ 所需吞吐 **{t.get('required_throughput_questions_per_min','-')} 题/分**"
             f"（每题 {t.get('required_seconds_per_question','-')} 秒），"
             f"正确率门槛 **{t.get('accuracy_target_percent','-')}%**。")
    L.append(f"相对 0.3.0 基线 {t.get('baseline_qpm','-')} 题/分，需提速 "
             f"**{t.get('needed_speedup_vs_baseline','-')} 倍**。")
    L.append("")
    L.append("## 二、参数矩阵实测")
    L.append("")
    L.append("| 配置 | 题量 | 用时(s) | 吞吐(题/分) | 每题(s) | 块数 | 缺答 | 错误 | 正确率 |")
    L.append("|---|---:|---:|---:|---:|---:|---:|---:|---:|")
    for r in rows:
        if r.get("error"):
            L.append(f"| {r['label']} | - | - | - | - | - | - | - | ERROR: {r['error']} |")
            continue
        c = r.get("config", {})
        tag = (f"compact={'Y' if c.get('compact_prompt') else 'N'} "
               f"json={'Y' if c.get('use_json_format') else 'N'} "
               f"ctx={c.get('num_ctx')} c={c.get('concurrency')} s={c.get('chunk_size')}")
        L.append(f"| {r['label']} `{tag}` | {r['volume']} | {r['elapsed_s']} | "
                 f"{r['qpm']} | {r['seconds_per_question']} | {r['chunks']} | "
                 f"{r['missing_answers']} | {r['error_count']} | "
                 f"{r.get('accuracy', '—')}{'%' if 'accuracy' in r else ''} |")
    L.append("")
    L.append("> 计时已隔离冷启动（warmup 单独计时并排除）。所有数据为实测，非外推。")
    L.append("")
    if ver:
        L.append("## 三、整卷验收（60 题真实卷）")
        L.append("")
        L.append(f"**结论：{ver.get('verdict')}**")
        L.append("")
        ch = ver.get("checks", {})
        sp, ac = ch.get("speed", {}), ch.get("accuracy", {})
        L.append(f"- 速度：实测 {sp.get('measured_s')} 秒 / 上限 {sp.get('limit_s')} 秒，"
                 f"{'达标' if sp.get('ok') else '未达标'}"
                 f"（余量 {sp.get('margin_s')} 秒；仍需提速 {sp.get('needed_speedup')} 倍）")
        L.append(f"- 正确率：{ac.get('measured_percent')}% / 门槛 {ac.get('limit_percent')}%，"
                 f"{'达标' if ac.get('ok') else '未达标'}"
                 f"（{ac.get('correct')}/{ac.get('total')}）")
        wq = ver.get("wrong_questions", [])
        if wq:
            L.append("")
            L.append("错题明细：")
            for w in wq[:20]:
                L.append(f"- {w['question_id']} ({w['type']}) gold={w['gold']} got={w['got']}")
        L.append("")
    L.append("## 四、方法与边界")
    L.append("")
    L.append("- 题集为项目自主编写（`backend/data/volume60.json`），非题库、非搜索所得；测试类答案仅来自模型推理。")
    L.append("- 判分为纯函数复用，验收只跑一次推理，不重复计时。")
    L.append("- 纯 CPU 环境下多流并发会争抢核心，并发档位实测可能劣于单流，属真实约束。")
    L.append("- 若 `volume` 超过题集长度会循环复用并重新编号，此时吞吐存在轻微乐观偏差；"
             "默认 60 题卷不触发该路径。")
    L.append("")
    return "\n".join(L)


async def main_async(args):
    cfg = load_config()
    if args.preset:
        cfg = save_config({"speed_preset": args.preset,
                           **{k: v for k, v in speed.PRESETS[args.preset].items()
                              if k != "description"}})
        print(f"已应用档位：{args.preset}", flush=True)

    payload = {
        "environment": environment(),
        "model": cfg.model, "provider": cfg.provider,
        "source": args.source,
        "target": speed.target(cfg, args.volume or cfg.volume_questions),
        "grid": [], "verify": None,
    }
    if MATRIX.exists() and args.report:
        old = json.loads(MATRIX.read_text(encoding="utf-8"))
        payload["grid"] = old.get("grid", [])
        payload["verify"] = old.get("verify")

    if args.grid:
        print(f"开始网格扫描：{len(GRID)} 组，每组 {args.grid_volume} 题", flush=True)
        for label, ov in GRID:
            print(f"  -> {label} ...", flush=True)
            row = await run_one(cfg, label, ov, args.grid_volume,
                                args.source if args.grid_volume <= 25 else "volume60",
                                args.warmup, args.score)
            payload["grid"].append(row)
            print("     " + json.dumps({k: row.get(k) for k in
                                       ("elapsed_s", "qpm", "accuracy", "error_count", "error")},
                                      ensure_ascii=False), flush=True)

    if args.verify:
        v = args.volume or cfg.volume_questions
        print(f"开始整卷验收：{v} 题", flush=True)
        ver = await speed.verify(cfg, v, "volume60" if v > 25 else args.source,
                                 args.warmup, None)
        payload["verify"] = ver
        print(json.dumps({"verdict": ver["verdict"], "checks": ver["checks"]},
                         ensure_ascii=False, indent=2), flush=True)

    REPORTS.mkdir(parents=True, exist_ok=True)
    DOCS.mkdir(parents=True, exist_ok=True)
    MATRIX.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    (DOCS / "REPORT.md").write_text(render_markdown(payload), encoding="utf-8")
    print(f"\n报告已写入：\n  {MATRIX}\n  {DOCS / 'REPORT.md'}", flush=True)


def main():
    p = argparse.ArgumentParser(description="UAA 速度达标实测")
    p.add_argument("--grid", action="store_true", help="运行参数矩阵扫描")
    p.add_argument("--verify", action="store_true", help="运行整卷验收")
    p.add_argument("--report", action="store_true", help="载入历史数据重渲染报告")
    p.add_argument("--preset", choices=list(speed.PRESETS), help="先应用速度档位")
    p.add_argument("--volume", type=int, help="验收/目标题量（默认取配置 volume_questions）")
    p.add_argument("--grid-volume", type=int, default=25, help="每组扫描题量（默认 25）")
    p.add_argument("--source", default="sample", choices=["sample", "volume60"])
    p.add_argument("--score", action="store_true", help="扫描时同时判分记录正确率")
    p.add_argument("--no-warmup", dest="warmup", action="store_false")
    p.set_defaults(warmup=True)
    a = p.parse_args()
    if not (a.grid or a.verify or a.report or a.preset):
        p.print_help()
        return
    asyncio.run(main_async(a))


if __name__ == "__main__":
    main()
