"""探针 2：控制变量实验。
1) 打印精简提示词下模型的原始输出，定位 B/C 解析失败原因；
2) 区分「num_ctx 收益」与「KV cache 预热收益」（同配置连跑两次）；
3) 实测 Ollama 并发是「真并行」还是「排队串行」——这是本地吞吐上限的决定因素。

用 4 组不同的 5 题，避免相同输入导致的 KV cache 完全命中干扰。
"""
from __future__ import annotations

import asyncio
import json
import sys
import time
from pathlib import Path

import httpx

sys.stdout.reconfigure(encoding="utf-8")

URL = "http://127.0.0.1:11434/api/chat"
MODEL = "qwen2.5:3b"
BENCH = Path(__file__).resolve().parents[1] / "data" / "benchmark.json"
ALL_Q = json.loads(BENCH.read_text(encoding="utf-8"))["questions"]
GROUPS = [ALL_Q[0:5], ALL_Q[5:10], ALL_Q[10:15], ALL_Q[15:20]]
GOLD = [{"q1": "B", "q2": "C", "q3": "B", "q4": "B", "q5": "B"},
        {"q6": "A", "q7": "C", "q8": "B", "q9": "B", "q10": "B"},
        {"q11": "AC", "q12": "AC", "q13": "AC", "q14": "AC"},
        {"q15": "B", "q16": "A", "q17": "B", "q18": "A"}]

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


def user_msg(qs):
    return json.dumps({"mode": "exam", "question_count": len(qs), "items": slim(qs)},
                      ensure_ascii=False)


def make_payload(qs, options=None, use_format=True):
    p = {
        "model": MODEL,
        "messages": [{"role": "system", "content": COMPACT_SYS},
                     {"role": "user", "content": user_msg(qs)}],
        "stream": False,
        "options": {"temperature": 0, "num_predict": 96, "num_ctx": 2048, **(options or {})},
        "keep_alive": "10m",
    }
    if use_format:
        p["format"] = "json"
    return p


async def one(client, qs, gold, tag, options=None, use_format=True, want_raw=False):
    p = make_payload(qs, options, use_format)
    t0 = time.perf_counter()
    try:
        r = await client.post(URL, json=p, timeout=180.0)
        r.raise_for_status()
        d = r.json()
    except Exception as e:
        return {"tag": tag, "error": f"{type(e).__name__}: {e}"}
    wall = round((time.perf_counter() - t0) * 1000, 1)
    content = d.get("message", {}).get("content", "")
    try:
        parsed = json.loads(content)
        items = parsed.get("answers", []) if isinstance(parsed, dict) else parsed
        amap = {str(x["question_id"]): x.get("answer", []) for x in items if isinstance(x, dict)}
    except Exception:
        amap = {}
    correct = 0
    for qid, g in gold.items():
        got = "".join(str(x).strip().upper() for x in amap.get(qid, []) if x)
        if got == g:
            correct += 1
    row = {
        "tag": tag, "wall_ms": wall,
        "prompt_tokens": d.get("prompt_eval_count", 0),
        "prompt_eval_ms": round(d.get("prompt_eval_duration", 0) / 1e6, 1),
        "output_tokens": d.get("eval_count", 0),
        "eval_ms": round(d.get("eval_duration", 0) / 1e6, 1),
        "load_ms": round(d.get("load_duration", 0) / 1e6, 1),
        "correct": correct, "parsed": bool(amap),
    }
    if want_raw:
        row["raw"] = content[:600]
    return row


async def main():
    rows = []
    async with httpx.AsyncClient() as c:
        # --- 1. 诊断：不带 format=json 时精简提示词的原始输出 ---
        r = await one(c, GROUPS[0], GOLD[0], "诊断_无format_json", use_format=False, want_raw=True)
        rows.append(r)
        print(json.dumps(r, ensure_ascii=False), flush=True)

        # --- 2. 预热效应：同配置同题组连跑两次 ---
        for i in (1, 2):
            r = await one(c, GROUPS[0], GOLD[0], f"预热_第{i}次")
            rows.append(r)
            print(json.dumps(r, ensure_ascii=False), flush=True)

        # --- 3. 并发真实性：1 / 2 / 4 路同时发不同题组 ---
        for n in (1, 2, 4):
            qs = [GROUPS[i % 4] for i in range(n)]
            gd = [GOLD[i % 4] for i in range(n)]
            t0 = time.perf_counter()
            res = await asyncio.gather(*[
                one(c, q, g, f"并发{n}_{i}") for i, (q, g) in enumerate(zip(qs, gd))
            ])
            wall = round((time.perf_counter() - t0) * 1000, 1)
            tot = sum(x.get("wall_ms", 0) for x in res)
            ok = sum(x.get("correct", 0) for x in res)
            row = {"tag": f"并发{n}_汇总", "wall_ms": wall,
                   "sum_individual_ms": tot, "requests": n,
                   "correct_total": ok,
                   "per_request_avg_ms": round(tot / n, 1),
                   "parallel_speedup": round(tot / wall, 2) if wall else 0}
            rows.append(row)
            for x in res:
                rows.append(x)
            print(json.dumps(row, ensure_ascii=False), flush=True)

    out = Path(__file__).with_name("probe2_result.json")
    out.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
    print("SAVED", out, flush=True)


if __name__ == "__main__":
    asyncio.run(main())
