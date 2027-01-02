"""受控探针：验证「填空/简答只输出核心关键词」对 decode token 与正确率的影响。

只读实验，不修改生产代码与配置。与 diag_tail_latency.py 逐块同口径：
  - 同一 volume60.json、同一 hybrid 分块计划、同一 Ollama 原生 /api/chat
  - 交替执行 default / short 两变体各 2 轮，消除系统负载漂移
  - 直接调用 evaluator.score 判分（与 /speed/verify 同一判分器）
"""
from __future__ import annotations

import json
import sys
import time
from datetime import datetime
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from config import load_config
from services import ai_service, evaluator, speed
from services.prompt import build_messages

REPORTS = Path(__file__).resolve().parents[1] / "reports"

SHORT_TEXT_SYSTEM = """答题引擎。只凭自身知识推理，禁止联网搜索、禁止查询题库。
严格输出 JSON，顶层键必须是 answers，值为数组；每一项只含 question_id 与 answer，禁止输出 confidence、explanation 或任何额外文字。
单选/判断：answer 只含 1 个 option_id；多选：含全部正确 option_id；
填空/简答：只输出最核心的关键词或短语，不超过 8 个汉字，不要写完整句子、不要解释。
不确定的题目也要给出最可能的答案，不要留空、不要写「不知道」。
格式：{"answers":[{"question_id":"q1","answer":["B"]}]}
"""


def build_payload(chunk, ccfg, short_text: bool):
    messages = build_messages(
        chunk, "exam", {}, compact=ccfg.compact_prompt,
        compact_answer_format=ccfg.compact_answer_format,
    )
    if short_text and not ccfg.compact_answer_format:
        messages[0]["content"] = SHORT_TEXT_SYSTEM
    return {
        "model": ccfg.model,
        "messages": messages,
        "stream": False,
        "options": ai_service._native_options(ccfg, len(chunk)),
        "keep_alive": ccfg.ollama_keep_alive,
        "format": "json",
    }


def run_round(client: httpx.Client, cfg, qs: list[dict], short_text: bool, label: str) -> dict:
    plan = ai_service._plan_chunks(qs, "exam", cfg)
    answers, tok_in, tok_out, prefill_ms, decode_ms, wall_ms = [], 0, 0, 0.0, 0.0, 0.0
    for chunk, ccfg in plan:
        payload = build_payload(chunk, ccfg, short_text)
        t0 = time.perf_counter()
        resp = client.post(ai_service._native_base(ccfg) + "/api/chat",
                           json=payload, timeout=ccfg.request_timeout)
        wall_ms += (time.perf_counter() - t0) * 1000
        resp.raise_for_status()
        d = resp.json()
        prefill_ms += d.get("prompt_eval_duration", 0) / 1e6
        decode_ms += d.get("eval_duration", 0) / 1e6
        tok_in += d.get("prompt_eval_count", 0)
        tok_out += d.get("eval_count", 0)
        content = d.get("message", {}).get("content", "")
        answers.extend(ai_service._answers_from(ai_service._extract_json(content), chunk))
    sc = evaluator.score(qs, answers)
    return {
        "label": label, "short_text": short_text,
        "wall_s": round(wall_ms / 1000, 2),
        "decode_s": round(decode_ms / 1000, 2),
        "prefill_s": round(prefill_ms / 1000, 2),
        "eval_tokens": tok_out, "prompt_tokens": tok_in,
        "accuracy": sc["accuracy"], "correct": sc["correct"],
        "by_type": sc["by_type"],
        "wrong_questions": [r["question_id"] for r in sc["details"] if not r["correct"]],
        "missing": [a["question_id"] for a in answers if a.get("status") == "missing"],
        "text_answers": {a["question_id"]: a.get("answer")
                         for a in answers if a["question_id"] in ("q55", "q56", "q59", "q60")},
    }


def main():
    cfg = load_config()
    qs = speed.load_questions(60, "volume60")
    out = {"measured_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
           "purpose": "受控探针：简答关键词化对 decode token 与正确率的影响（交替对照）",
           "rounds": []}
    with httpx.Client() as client:
        # 双分支 warmup（default 与 short 各预热一次，避免首次 prefill 长尾污染）
        wq = speed.warmup_questions(cfg, qs)
        for st in (False, True):
            for chunk, ccfg in ai_service._plan_chunks(wq, "exam", cfg):
                client.post(ai_service._native_base(ccfg) + "/api/chat",
                            json=build_payload(chunk, ccfg, st),
                            timeout=ccfg.request_timeout).raise_for_status()
        for r in (1, 2):
            for st in (False, True):
                tag = f"{'short' if st else 'default'}_r{r}"
                res = run_round(client, cfg, qs, st, tag)
                out["rounds"].append(res)
                print(f"[{tag}] wall={res['wall_s']}s decode={res['decode_s']}s "
                      f"prefill={res['prefill_s']}s tokens={res['eval_tokens']} "
                      f"acc={res['accuracy']}% wrong={res['wrong_questions']}", flush=True)
    p = REPORTS / "probe_short_text.json"
    p.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"saved: {p}")


if __name__ == "__main__":
    main()
