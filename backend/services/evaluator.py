"""正确率评测：用项目自带的、自主编写的标注模拟题集跑分。

规则：
- 题集全部自出（非题库、非搜索所得），符合「不能搜题做」的要求。
- 只调用模型推理，无任何检索。
- 如实返回正确率，不虚报；按题型分组统计，便于定位弱项。
"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path

from config import Config, DATA_DIR
from services import ai_service

BENCHMARK_PATH = DATA_DIR / "benchmark.json"


def _norm(s: str) -> str:
    s = str(s).strip().lower()
    s = re.sub(r"[\s,，.。;；:：、'\"()（）]", "", s)
    return s


def _hit(gold: list[str], got: list[str], keywords: list[str],
         qtype: str) -> bool:
    g = {_norm(x) for x in gold if _norm(x)}
    a = {_norm(x) for x in got if _norm(x)}
    if not a:
        return False
    if qtype in ("single_choice", "multiple_choice", "true_false"):
        # 选项标识：要求完全一致
        return g == a
    # 填空/简答：标准答案或任一关键词命中即可
    if g & a:
        return True
    joined = " ".join(a)
    return any(_norm(k) and _norm(k) in joined for k in keywords)


def load_benchmark() -> dict:
    return json.loads(BENCHMARK_PATH.read_text(encoding="utf-8"))


def score(questions: list[dict], answers: list[dict]) -> dict:
    """纯判分：给定题目与答案，返回正确率统计。不触发任何模型调用。

    抽成独立函数是为了让 /speed/verify 能用「一次推理」同时测吞吐与正确率，
    避免为了判分把整卷再跑一遍（本地 CPU 上这一遍要 1~2 分钟）。
    """
    answers = answers or []
    amap = {str(a.get("question_id")): a for a in answers}
    details, by_type = [], {}
    correct = 0
    for q in questions:
        qid = str(q.get("question_id"))
        a = amap.get(qid, {})
        ok = _hit(q.get("gold", []), a.get("answer", []),
                  q.get("keywords", []), q["type"])
        correct += int(ok)
        row = {
            "question_id": qid, "type": q["type"],
            "gold": q.get("gold", []), "got": a.get("answer", []),
            "confidence": a.get("confidence", 0), "correct": ok,
        }
        details.append(row)
        t = by_type.setdefault(q["type"], {"total": 0, "correct": 0})
        t["total"] += 1
        t["correct"] += int(ok)

    total = len(questions)
    accuracy = round(correct / total * 100, 2) if total else 0.0
    return {
        "total": total,
        "correct": correct,
        "accuracy": accuracy,
        "by_type": {k: {**v, "accuracy": round(v["correct"] / v["total"] * 100, 1)}
                    for k, v in by_type.items()},
        "details": details,
    }


async def evaluate(cfg: Config, limit: int | None = None) -> dict:
    data = load_benchmark()
    qs = data["questions"]
    if limit:
        qs = qs[:limit]

    t0 = time.perf_counter()
    result = await ai_service.answer_batch(qs, "exam", {}, cfg)
    elapsed = round((time.perf_counter() - t0) * 1000, 1)

    s = score(qs, result["answers"])
    accuracy = s["accuracy"]
    total = s["total"]
    return {
        "benchmark": data["name"],
        **s,
        "target": 90.0,
        "target_met": accuracy >= 90.0,
        "model": cfg.model, "provider": cfg.provider,
        "elapsed_ms": elapsed,
        "throughput_questions_per_min": round(total / (elapsed / 60000), 1) if elapsed else 0,
        "errors": result.get("errors", []),
        "note": "正确率如实计算。若未达 90%，需换更强模型（自带 API Key 或更大本地模型），见 docs/PLAN.md。",
    }
