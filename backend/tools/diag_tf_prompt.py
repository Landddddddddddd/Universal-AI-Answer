"""判断题格式/提示词诊断（只读实验，不修改生产代码与配置）。

目的：区分 1.5b 判断题 40% 正确率的根因是「输出格式/提示词语义歧义」
还是「小模型能力不足」。

用法：python tools/diag_tf_prompt.py [model]
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from services.ai_service import _expand_answer, _extract_json
from services.prompt import EXAM_TUPLE_SYSTEM, build_messages

OLLAMA = "http://127.0.0.1:11434/api/chat"
VOLUME = Path(__file__).resolve().parents[1] / "data" / "volume60.json"
MODEL = sys.argv[1] if len(sys.argv) > 1 else "qwen2.5:1.5b"


def parse_tuple(parsed, questions):
    """解析 tuple 格式 {"a": [["q1","B"], ...]}。"""
    if not isinstance(parsed, dict):
        return {}
    rows = parsed.get("a") or parsed.get("answers") or []
    out = {}
    for row in rows:
        if isinstance(row, list) and len(row) >= 2:
            out[str(row[0])] = _expand_answer(row[1:])
    return out


def parse_standard(parsed, questions):
    """解析标准格式 {"answers": [{"question_id":"q1","answer":["B"]}]}。"""
    if not isinstance(parsed, dict):
        return {}
    rows = parsed.get("answers") or []
    out = {}
    for row in rows:
        if isinstance(row, dict) and "question_id" in row:
            ans = row.get("answer", [])
            out[str(row["question_id"])] = _expand_answer(ans)
    return out


def ask(client, messages):
    r = client.post(OLLAMA, json={
        "model": MODEL,
        "messages": messages,
        "stream": False,
        "format": "json",
        "options": {"num_ctx": 2048, "keep_alive": "10m"},
    }, timeout=180)
    r.raise_for_status()
    return r.json()["message"]["content"]


def run_variant(client, name, messages, questions, parser):
    raw = ask(client, messages)
    parsed = _extract_json(raw)
    got_map = parser(parsed, questions) if parsed else {}
    rows = []
    for q in questions:
        qid = q["question_id"]
        got = got_map.get(qid, [])
        gold = q["gold"]
        ok = [str(x).strip().upper() for x in got] == [str(x).strip().upper() for x in gold]
        rows.append((qid, gold, got, ok))
    correct = sum(1 for r in rows if r[3])
    print(f"\n=== {name}: {correct}/{len(rows)} = {correct / len(rows) * 100:.2f}% ===")
    for qid, gold, got, ok in rows:
        if not ok:
            print(f"  错 {qid}: gold={gold} got={got}")
    print(f"  原始输出前 200 字: {raw[:200]!r}")
    return correct


def main():
    qs = [q for q in json.loads(VOLUME.read_text(encoding="utf-8"))["questions"]
          if q["type"] == "true_false"]
    print(f"模型: {MODEL} | 判断题数: {len(qs)}")

    with httpx.Client() as client:
        # A. 生产 hybrid 选择题分支（tuple 格式）
        msgs_a = build_messages(qs, "exam", {}, compact=True, compact_answer_format=True)
        run_variant(client, "A. hybrid 生产 tuple 格式", msgs_a, qs, parse_tuple)

        # B. 标准 JSON compact 格式
        msgs_b = build_messages(qs, "exam", {}, compact=True, compact_answer_format=False)
        run_variant(client, "B. 标准 JSON compact 格式", msgs_b, qs, parse_standard)

        # C. tuple 格式 + 通用判断题语义澄清（不针对具体题目）
        msgs_c = json.loads(json.dumps(msgs_a))
        msgs_c[0]["content"] += (
            "\n判断题专用规则：题目 options 中 option_id 为 A 表示「正确」、"
            "B 表示「错误」；answer 必须填写 option_id（A 或 B），不要填「正确/错误」文字。"
        )
        run_variant(client, "C. tuple + 判断题 A/B 语义澄清", msgs_c, qs, parse_tuple)

        # D. 完整提示词（带 explanation，用于观察是否因无 CoT 导致判断失误）
        msgs_d = build_messages(qs, "exam", {}, compact=False, compact_answer_format=False)
        run_variant(client, "D. 完整提示词（含 confidence/explanation）", msgs_d, qs, parse_standard)


if __name__ == "__main__":
    main()
