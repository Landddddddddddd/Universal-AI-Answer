"""预实验探针：直接调用 Ollama 原生 /api/chat，读取其暴露的真实计时字段，
量化「精简输出 / num_predict / num_ctx / format=json」各杠杆的收益。

仅用于测量，不改动业务代码。输出结构化 JSON 到 stdout。
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import httpx

sys.stdout.reconfigure(encoding="utf-8")

URL = "http://127.0.0.1:11434/api/chat"
MODEL = "qwen2.5:3b"
BENCH = Path(__file__).resolve().parents[1] / "data" / "benchmark.json"

QUESTIONS = json.loads(BENCH.read_text(encoding="utf-8"))["questions"][:5]
GOLD = {"q1": "B", "q2": "C", "q3": "B", "q4": "B", "q5": "B"}

FULL_SYS = """你是一个严谨的答题引擎。请仅凭你自身的知识与推理能力作答。

硬性规则：
1. 禁止联网搜索、禁止查询题库、禁止引用外部答案来源。你没有任何外部工具，只能靠自己推理。
2. 逐题给出答案，附带 0~1 的置信度 confidence 与简短解析 explanation。
3. 单选题/判断题：answer 数组只含 1 个选项标识（用题目给出的 option_id，如 "B"）。
   多选题：answer 数组含所有正确选项标识。
   填空题/简答题：answer 数组含 1 个文本答案，简洁准确。
4. 不确定的题目也要给出你判断的最可能答案，并把 confidence 调低（<0.6），不要留空、不要写「不知道」。
5. 严格输出 JSON，不要输出任何解释性文字、Markdown 代码块以外的内容。
6. 输出对象的顶层键必须是 "answers"，其值为数组；不要使用 "questions" 或其他键名。

输出格式（必须严格遵守，键名 answers 不可更改）：
{"answers":[{"question_id":"q1","answer":["B"],"confidence":0.92,"explanation":"..."}]}
"""

COMPACT_SYS = """答题引擎。只凭自身知识推理，禁止联网搜索或查题库。
严格输出 JSON，顶层键为 answers，值为数组。每项只含 question_id 与 answer，不要 confidence、不要 explanation、不要任何其他文字。
单选题/判断题 answer 只含 1 个 option_id；多选题含全部正确 option_id；填空/简答含 1 个简短文本。
格式：{"answers":[{"question_id":"q1","answer":["B"]}]}
"""


def slim(qs):
    out = []
    for q in qs:
        item = {"question_id": q["question_id"], "type": q["type"], "stem": q["stem"]}
        if q.get("options"):
            item["options"] = [{"option_id": o["option_id"], "label": o["label"]} for o in q["options"]]
        out.append(item)
    return out


USER = json.dumps({"mode": "exam", "question_count": len(QUESTIONS), "items": slim(QUESTIONS)},
                  ensure_ascii=False)


def parse_answers(text: str) -> dict:
    try:
        s = text.strip()
        if s.startswith("```"):
            s = s.split("```")[1].lstrip("json").strip()
        d = json.loads(s)
        items = None
        if isinstance(d, dict):
            for v in d.values():
                if isinstance(v, list) and v and isinstance(v[0], dict) and "question_id" in v[0]:
                    items = v
                    break
        elif isinstance(d, list):
            items = d
        if not items:
            return {}
        return {str(x["question_id"]): x.get("answer", []) for x in items if isinstance(x, dict)}
    except Exception:
        return {}


def run(name: str, system: str, options: dict, use_format: bool = False, timeout: float = 180.0):
    payload = {
        "model": MODEL,
        "messages": [{"role": "system", "content": system},
                     {"role": "user", "content": USER}],
        "stream": False,
        "options": {"temperature": 0, **options},
        "keep_alive": "10m",
    }
    if use_format:
        payload["format"] = "json"
    t0 = time.perf_counter()
    try:
        with httpx.Client() as c:
            r = c.post(URL, json=payload, timeout=timeout)
            r.raise_for_status()
            d = r.json()
    except Exception as e:
        return {"name": name, "error": f"{type(e).__name__}: {e}"}

    wall = round((time.perf_counter() - t0) * 1000, 1)
    content = d.get("message", {}).get("content", "")
    ans = parse_answers(content)
    correct = 0
    for qid, g in GOLD.items():
        got = ans.get(qid, [])
        if isinstance(got, list) and got and str(got[0]).strip().upper() == g:
            correct += 1
    ns = 1e9
    return {
        "name": name,
        "options": options,
        "format_json": use_format,
        "wall_ms": wall,
        "total_ms": round(d.get("total_duration", 0) / 1e6, 1),
        "load_ms": round(d.get("load_duration", 0) / 1e6, 1),
        "prompt_tokens": d.get("prompt_eval_count", 0),
        "prompt_eval_ms": round(d.get("prompt_eval_duration", 0) / 1e6, 1),
        "output_tokens": d.get("eval_count", 0),
        "eval_ms": round(d.get("eval_duration", 0) / 1e6, 1),
        "tok_per_s": round(d.get("eval_count", 0) / (d.get("eval_duration", 1) / ns), 1),
        "correct": correct,
        "parsed": bool(ans),
        "raw_len": len(content),
    }


def main():
    cases = [
        ("A_基线_完整提示词", FULL_SYS, {}, False),
        ("B_精简提示词_只输出答案", COMPACT_SYS, {}, False),
        ("C_精简+num_predict80", COMPACT_SYS, {"num_predict": 80}, False),
        ("D_精简+ctx2048+num_predict80", COMPACT_SYS, {"num_predict": 80, "num_ctx": 2048}, False),
        ("E_精简+ctx2048+format_json", COMPACT_SYS, {"num_predict": 80, "num_ctx": 2048}, True),
        ("F_精简+ctx1024+numbatch512", COMPACT_SYS,
         {"num_predict": 80, "num_ctx": 1024, "num_batch": 512}, False),
    ]
    rows = []
    for name, sysmsg, opt, fmt in cases:
        row = run(name, sysmsg, opt, fmt)
        rows.append(row)
        print(json.dumps(row, ensure_ascii=False), flush=True)
    out = Path(__file__).with_name("probe_result.json")
    out.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
    print("SAVED", out, flush=True)


if __name__ == "__main__":
    main()
