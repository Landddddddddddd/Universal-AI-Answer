"""结构杠杆探针：紧凑答案格式能否在保持 format=json 的前提下压缩 decode token。

动机：decode 约 11~12 tok/s 是主要成本。当前每题输出
  {"question_id":"q13","answer":["C"]}  约 20 token，
其中键名 question_id / answer 属冗余。改为 tuple 数组
  ["q13","C"]  约 6~8 token，理论上可省一半以上 decode。

本脚本不改任何生产代码，只做可行性验证：
  A 当前 compact 格式（基线） vs B 紧凑 tuple 格式
比较：输出 token 数、墙钟、解析后正确率、格式合法性。
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import httpx

from services import ai_service, evaluator, speed
from services.prompt import EXAM_COMPACT_SYSTEM, build_messages

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "reports" / "tuple_probe.json"
NATIVE = "http://127.0.0.1:11434"

TUPLE_SYSTEM = """答题引擎。只凭自身知识推理，禁止联网搜索、禁止查询题库。
严格输出 JSON：顶层键必须是 a，值为数组；每个元素本身也是数组，第 1 个是 question_id，其后是答案。
单选/判断/填空/简答给 1 个答案；多选给多个答案。禁止输出其他字段、键名、confidence、explanation 或任何文字。
格式：{"a":[["q1","B"],["q2","A","C"],["q3","北京"]]}
"""


def call(messages: list[dict], nq: int) -> tuple[dict, float]:
    payload = {"model": "qwen2.5:3b", "messages": messages, "stream": False,
               "format": "json", "keep_alive": "10m",
               "options": {"temperature": 0, "num_predict": max(64, nq * 32 + 48),
                           "num_ctx": 2048}}
    t0 = time.perf_counter()
    with httpx.Client(trust_env=False, timeout=180) as c:
        r = c.post(NATIVE + "/api/chat", json=payload)
        r.raise_for_status()
        d = r.json()
    return d, round((time.perf_counter() - t0) * 1000, 1)


def coerce_tuple(content: str, questions: list[dict]) -> tuple[list[dict], str]:
    """把紧凑 tuple 结构转成标准答案对象列表；返回 (answers, 原始内容)。"""
    parsed = ai_service._extract_json(content)
    if isinstance(parsed, dict) and isinstance(parsed.get("a"), list):
        items = []
        for row in parsed["a"]:
            if isinstance(row, list) and len(row) >= 2:
                items.append({"question_id": str(row[0]),
                              "answer": [str(x) for x in row[1:]]})
        return ai_service._normalize_answers({"answers": items}, questions), content
    return ai_service._normalize_answers(parsed, questions), content


def main():
    all60 = speed.load_questions(60, "volume60")
    mix = [dict(all60[i]) for i in range(0, 60, 3)][:10]
    for i, q in enumerate(mix):
        q["question_id"] = f"t{i + 1:02d}"

    user = {"mode": "exam", "question_count": len(mix),
            "items": [{"question_id": q["question_id"], "type": q["type"],
                       "stem": q["stem"],
                       "options": [{"option_id": o["option_id"], "label": o["label"]}
                                   for o in q.get("options", [])]} for q in mix]}
    user_text = json.dumps(user, ensure_ascii=False)

    variants = {
        "A_current_compact": [{"role": "system", "content": EXAM_COMPACT_SYSTEM},
                              {"role": "user", "content": user_text}],
        "B_tuple": [{"role": "system", "content": TUPLE_SYSTEM},
                    {"role": "user", "content": user_text}],
    }
    rows = []
    for name, msgs in variants.items():
        # 每种提示词独立预热：换 system 会让 KV cache 失效（实测 prefill
        # 从 ~0.1s 涨到 ~11.8s），若共用一次预热，会把冷启动误算成格式代价。
        call(msgs, len(mix))
        print(f"{name} 预热完成（cache 已建立）", flush=True)
        d, wall = call(msgs, len(mix))
        content = d.get("message", {}).get("content", "")
        ans, _ = coerce_tuple(content, mix)
        sc = evaluator.score(mix, ans)
        rows.append({
            "variant": name, "wall_ms": wall,
            "output_tokens": d.get("eval_count", 0),
            "decode_tok_s": round(d.get("eval_count", 0) /
                                  ((d.get("eval_duration", 0) or 1) / 1e9), 2),
            "prompt_eval_ms": round((d.get("prompt_eval_duration", 0) or 0) / 1e6, 1),
            "missing": sum(1 for a in ans if a.get("status") != "ok"),
            "accuracy": sc["accuracy"],
            "raw_output": content[:400],
        })
        print(json.dumps({k: v for k, v in rows[-1].items() if k != "raw_output"},
                         ensure_ascii=False), flush=True)
        print("  raw:", content[:220].replace("\n", " "), flush=True)

    a, b = rows[0], rows[1]
    payload = {
        "measured_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "question_count": len(mix), "variants": rows,
        "token_reduction_percent": round(
            (1 - b["output_tokens"] / a["output_tokens"]) * 100, 1) if a["output_tokens"] else None,
        "wall_reduction_percent": round((1 - b["wall_ms"] / a["wall_ms"]) * 100, 1),
        "accuracy_delta": b["accuracy"] - a["accuracy"],
        "verdict_feasible": (b["missing"] == 0 and b["accuracy"] >= a["accuracy"]
                             and b["output_tokens"] < a["output_tokens"]),
    }
    print("\n" + json.dumps({k: v for k, v in payload.items() if k != "variants"},
                            ensure_ascii=False, indent=2), flush=True)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n已写入 {OUT}", flush=True)


if __name__ == "__main__":
    main()
