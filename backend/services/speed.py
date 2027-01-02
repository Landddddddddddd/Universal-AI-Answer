"""「2 分钟达标」速度优化路线：可复现基准 + 目标换算 + 整卷验收。

设计原则（对应「可验证」要求）：
1. 目标不写死：一小时卷题量 volume_questions、目标用时 target_seconds、
   正确率门槛 accuracy_target 都是可配置项，达标线由换算得出。
2. 不用外推：验收直接用 60 题整卷实测墙钟时间，而不是拿 25 题吞吐乘系数。
3. 单次推理同时拿吞吐与正确率：复用 evaluator.score，判分不触发第二次推理。
4. 冷启动隔离：warmup 把「模型加载 / num_ctx 切换重载 / KV cache 建立」
   排除在计时之外，否则首次测量会被 2~9 秒的加载时间污染。
5. 全程只走模型推理，题目自主编写，禁止联网搜题。
"""
from __future__ import annotations

import time
from dataclasses import replace
from pathlib import Path

from config import DATA_DIR, Config, load_config, save_config
from services import ai_service, evaluator

VOLUME_PATH = DATA_DIR / "volume60.json"
SAMPLE_PATH = DATA_DIR / "benchmark.json"

# 0.3.0 基线（修复超时失真后的实测值，完整提示词 / 并发2 / chunk5）
# 来源：本会话 /evaluate 实测 25 题 117.7s => 12.7 题/分
BASELINE_QPM = 12.7

# 六档速度方案：全部可切换、全部可实测，不是纸面方案。
# 依据 tools/probe_ollama.py 与 tools/probe2_ollama.py 的实测：
#   输出 token 数是最主要成本；纯 CPU 上多流并发相互争抢核心，属负收益。
# 最终结论见 docs/speed/REPORT.md：hybrid 为当前最优档位，累计 18 次整卷验收
# 15 PASS / 3 FAIL（PASS 率 83.3%，53.41–202.0s；按加固前后分层：
# 加固前 13 次 11 PASS/2 FAIL，加固后 keep_alive=60m + 启动预热 3 次 2 PASS/1 FAIL，
# 参数排查同配置基线对照 2 次 2 PASS/0 FAIL），
# 加固消除冷态触发条件但未消除纯 CPU 长尾噪声，CPU 参数调优判定为阴性结果，暂不宣称稳定达标；
# 其余档位均保留为对照/实验档，结论如实写入各自 description。
PRESETS: dict[str, dict] = {
    "quality": {
        "description": "正确率优先，保留完整提示词与解析输出；最慢，用于对照基线",
        "compact_prompt": False, "compact_answer_format": False,
        "use_json_format": False, "use_native_api": True,
        "num_ctx": 4096, "max_tokens": 0, "concurrency": 2, "chunk_size": 5,
        "ollama_num_parallel": 1,
    },
    "balanced": {
        "description": "标准格式对照组：正确率 93.33% 达标，但重复整卷验收用时 126.58–129.18s 超 120s 门槛、0/5 PASS；单次 113.6s PASS 属乐观样本，不作为结论",
        "compact_prompt": True, "compact_answer_format": False,
        "use_json_format": True, "use_native_api": True,
        "num_ctx": 2048, "max_tokens": 0, "concurrency": 1, "chunk_size": 5,
        "ollama_num_parallel": 1,
    },
    "turbo": {
        "description": "大分块；实测整卷 FAIL（超时且正确率 88.33%），保留作反例对照",
        "compact_prompt": True, "compact_answer_format": False,
        "use_json_format": True, "use_native_api": True,
        "num_ctx": 2048, "max_tokens": 0, "concurrency": 1, "chunk_size": 10,
        "ollama_num_parallel": 1,
    },
    "slim": {
        "description": "紧凑 tuple 极速档：decode token -59%、墙钟 -61%，整卷 66.82–79.73s 速度达标，但正确率仅 86.67% 未过 90% 门槛",
        "compact_prompt": True, "compact_answer_format": True,
        "use_json_format": True, "use_native_api": True,
        "num_ctx": 2048, "max_tokens": 0, "concurrency": 1, "chunk_size": 5,
        "ollama_num_parallel": 1,
    },
    "hybrid": {
        "description": "推荐默认（当前最优）：按题型分流，44 道选择题走紧凑 tuple、16 道填空/简答走标准格式；累计 18 次 60 题整卷 15 PASS / 3 FAIL（PASS 率 83.3%，53.41–202.0s，最低正确率 91.67% 距门槛仅 1 题；加固前 13 次 11 PASS/2 FAIL，加固后 keep_alive=60m + 启动预热 3 次 2 PASS/1 FAIL，参数排查同配置基线对照 2 次全 PASS；202.0s 长尾 FAIL 出现在已预热热态）",
        "compact_prompt": True, "compact_answer_format": False,
        "hybrid_answer_format": True,
        "use_json_format": True, "use_native_api": True,
        "num_ctx": 2048, "max_tokens": 0, "concurrency": 1, "chunk_size": 5,
        "ollama_num_parallel": 1,
    },
    "hybrid_short": {
        "description": "在 hybrid 基础上要求填空/简答只输出核心关键词短语；交替对照 2 轮实测 decode token -5%~-10%、decode 时间 -6.8~8.6s、正确率两轮均 93.33% 且错题集合不变；收益有限、对 prefill/系统负载长尾无效，作为可选档位保留",
        "compact_prompt": True, "compact_answer_format": False,
        "hybrid_answer_format": True, "short_text_answer": True,
        "use_json_format": True, "use_native_api": True,
        "num_ctx": 2048, "max_tokens": 0, "concurrency": 1, "chunk_size": 5,
        "ollama_num_parallel": 1,
    },
}

# 未显式声明的档位一律关闭分流与关键词化，避免 save_config 合并残留导致档位串味。
for _preset in PRESETS.values():
    _preset.setdefault("hybrid_answer_format", False)
    _preset.setdefault("short_text_answer", False)


def preset_list() -> dict:
    return {
        "presets": [
            {"name": k, **v} for k, v in PRESETS.items()
        ],
        "current": load_config().speed_preset,
        "note": "六档均为可运行的真实配置，切换后立即生效；hybrid_short 为 hybrid 的可选关键词化变体（decode -8% 左右、正确率不变，对长尾无效）；默认 hybrid 为当前最优档位：累计 18 次整卷验收 15 PASS / 3 FAIL（PASS 率 83.3%，53.41–202.0s）；加固前 13 次 11 PASS/2 FAIL（158.13s / 125.02s 为冷态首跑），加固后 keep_alive=60m + 后端启动预热 3 次 2 PASS/1 FAIL（202.0s 长尾发生在已预热热态），参数排查同配置基线对照 2 次 2 PASS。启动预热消除了模型卸载导致的冷态首跑，但未消除纯 CPU 计时长尾噪声；num_thread / num_batch / num_ctx / chunk_size / max_tokens 调优经对照判定为阴性结果，生产配置保持默认，暂不宣称稳定达标；其余为对照/实验档。判定以 docs/speed/REPORT.md 为准，勿只引用早期全 PASS 的子集。",
    }


def apply_preset(name: str) -> Config:
    if name not in PRESETS:
        raise ValueError(f"未知档位：{name}，可选 {list(PRESETS)}")
    patch = {k: v for k, v in PRESETS[name].items() if k != "description"}
    return save_config({"speed_preset": name, **patch})


def target(cfg: Config, volume: int | None = None) -> dict:
    """把「2 分钟做完 1 小时卷量」换算成可判定的数值门槛。"""
    v = int(volume or cfg.volume_questions)
    sec = float(cfg.target_seconds)
    required_qpm = v / (sec / 60.0)
    return {
        "definition": "一小时限时题量的卷子，必须在目标用时内高质量完成",
        "volume_questions": v,
        "target_seconds": sec,
        "required_throughput_questions_per_min": round(required_qpm, 2),
        "required_seconds_per_question": round(sec / v, 3),
        "accuracy_target_percent": cfg.accuracy_target,
        "rule": "实测整卷墙钟用时 <= target_seconds 且 正确率 >= accuracy_target_percent",
        "baseline_qpm": BASELINE_QPM,
        "needed_speedup_vs_baseline": round(required_qpm / BASELINE_QPM, 2),
        "note": "题量定义可配置。若实际卷子题量不同，请用 volume 参数重算门槛。",
    }


def _read(path: Path) -> list[dict]:
    import json
    return json.loads(path.read_text(encoding="utf-8"))["questions"]


def load_questions(volume: int, source: str = "volume60") -> list[dict]:
    """取题。source=volume60 用真实 60 题卷；source=sample 用 25 题快速卷。
    volume 超过题集长度时循环复用并重新编号，保证 question_id 唯一。"""
    pool = _read(VOLUME_PATH if source == "volume60" else SAMPLE_PATH)
    if volume <= len(pool):
        return pool[:volume]
    out = []
    for i in range(volume):
        q = dict(pool[i % len(pool)])
        q["question_id"] = f"v{i + 1:03d}"
        out.append(q)
    return out


def with_overrides(cfg: Config, overrides: dict | None) -> Config:
    """生成临时配置（不落盘），用于网格扫描。"""
    if not overrides:
        return cfg
    valid = {k: v for k, v in overrides.items() if hasattr(cfg, k)}
    valid["speed_preset"] = "custom"
    return replace(cfg, **valid)


def config_fingerprint(cfg: Config) -> dict:
    return {
        "speed_preset": cfg.speed_preset,
        "provider": cfg.provider, "model": cfg.model,
        "compact_prompt": cfg.compact_prompt,
        "compact_answer_format": cfg.compact_answer_format,
        "hybrid_answer_format": getattr(cfg, "hybrid_answer_format", False),
        "short_text_answer": getattr(cfg, "short_text_answer", False),
        "use_json_format": cfg.use_json_format,
        "use_native_api": cfg.use_native_api,
        "num_ctx": cfg.num_ctx, "max_tokens": cfg.max_tokens,
        "ollama_keep_alive": getattr(cfg, "ollama_keep_alive", "60m"),
        "concurrency": cfg.concurrency, "chunk_size": cfg.chunk_size,
    }


def warmup_questions(cfg: Config, qs: list[dict]) -> list[dict]:
    """为 warmup 选题：hybrid 需覆盖 tuple 与标准格式两个分支各至少一题。

    hybrid 有两套 system prompt：选择题 tuple 分支 + 填空/简答标准格式分支。
    只用前几题（全是选择题）只会预热 tuple 分支，文本题首块仍要承担
    KV cache 冷启动（换 system prompt 后 prompt_eval 可涨到约 11.8 秒），
    因此 warmup 必须覆盖两个分支各至少一题，让 _plan_chunks 生成两种分块。
    非分流配置只有一套提示词，前 2 题足够建立 KV cache。
    """
    if getattr(cfg, "hybrid_answer_format", False) and any(
            q.get("type") in ai_service.TEXT_TYPES for q in qs):
        choice_warm = [q for q in qs if q.get("type") not in ai_service.TEXT_TYPES][:2]
        text_warm = [q for q in qs if q.get("type") in ai_service.TEXT_TYPES][:1]
        return choice_warm + text_warm
    return qs[:min(2, len(qs))]


async def warmup_prompt_cache(cfg: Config, source: str = "volume60") -> dict:
    """双分支预热：把模型加载 + KV cache 建立成本放在验收窗口之外。"""
    t = time.perf_counter()
    qs = load_questions(cfg.volume_questions, source)
    warm_qs = warmup_questions(cfg, qs)
    await ai_service.answer_batch(warm_qs, "exam", {}, cfg)
    return {"ms": round((time.perf_counter() - t) * 1000, 1), "questions": len(warm_qs)}


async def run_benchmark(cfg: Config, volume: int | None = None,
                        source: str = "volume60", warmup: bool = True,
                        overrides: dict | None = None) -> dict:
    """可复现基准：固定题集 + 冷启动隔离 + 一次推理。返回吞吐与原始答案。"""
    run_cfg = with_overrides(cfg, overrides)
    v = int(volume or run_cfg.volume_questions)
    qs = load_questions(v, source)

    warmup_ms = 0.0
    if warmup:
        t = time.perf_counter()
        await ai_service.answer_batch(warmup_questions(run_cfg, qs), "exam", {}, run_cfg)
        warmup_ms = round((time.perf_counter() - t) * 1000, 1)

    t0 = time.perf_counter()
    result = await ai_service.answer_batch(qs, "exam", {}, run_cfg)
    elapsed_ms = round((time.perf_counter() - t0) * 1000, 1)
    elapsed_s = elapsed_ms / 1000.0
    qpm = round(v / (elapsed_ms / 60000.0), 2) if elapsed_ms else 0.0
    missing = sum(1 for a in result["answers"] if a.get("status") != "ok")

    return {
        "volume": v, "source": source,
        "elapsed_ms": elapsed_ms, "elapsed_s": round(elapsed_s, 2),
        "throughput_questions_per_min": qpm,
        "seconds_per_question": round(elapsed_s / v, 3) if v else 0,
        "warmup_ms_excluded": warmup_ms,
        "chunks": result.get("chunks", 0),
        "missing_answers": missing,
        "errors": result.get("errors", []),
        "config": config_fingerprint(run_cfg),
        "answers": result["answers"],
    }


async def verify(cfg: Config, volume: int | None = None,
                 source: str = "volume60", warmup: bool = True,
                 overrides: dict | None = None) -> dict:
    """整卷验收：一次推理同时得到墙钟用时与正确率，双门槛判定。"""
    run_cfg = with_overrides(cfg, overrides)
    v = int(volume or run_cfg.volume_questions)
    qs = load_questions(v, source)
    t = target(run_cfg, v)

    bench = await run_benchmark(run_cfg, v, source, warmup, overrides)
    score = evaluator.score(qs, bench["answers"])

    speed_ok = bench["elapsed_s"] <= t["target_seconds"]
    acc_ok = score["accuracy"] >= t["accuracy_target_percent"]
    speed_gap = round(bench["elapsed_s"] / t["target_seconds"], 3)

    return {
        "verdict": "PASS" if (speed_ok and acc_ok) else "FAIL",
        "checks": {
            "speed": {
                "ok": speed_ok,
                "measured_s": bench["elapsed_s"],
                "limit_s": t["target_seconds"],
                "margin_s": round(t["target_seconds"] - bench["elapsed_s"], 2),
                "needed_speedup": speed_gap if not speed_ok else 1.0,
            },
            "accuracy": {
                "ok": acc_ok,
                "measured_percent": score["accuracy"],
                "limit_percent": t["accuracy_target_percent"],
                "correct": score["correct"], "total": score["total"],
            },
        },
        "target": t,
        "measurement": {k: v for k, v in bench.items() if k != "answers"},
        "accuracy": {"accuracy": score["accuracy"], "correct": score["correct"],
                     "total": score["total"], "by_type": score["by_type"]},
        "wrong_questions": [
            {"question_id": r["question_id"], "type": r["type"],
             "gold": r["gold"], "got": r["got"]}
            for r in score["details"] if not r["correct"]
        ],
        "note": "整卷实测，无外推；题集为本项目自主编写，测试类答案仅来自模型推理。",
    }
