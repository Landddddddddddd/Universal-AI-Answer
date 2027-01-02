"""用更快模型复现 run7 冷启动整卷验收，落盘完整响应。

用法（在 backend 目录）：
    python tools/verify_faster_model.py qwen2.5:1.5b cold      # 冷态首跑（hybrid）
    python tools/verify_faster_model.py qwen2.5:1.5b warm      # 热态复跑
    python tools/verify_faster_model.py qwen2.5:1.5b cold 2    # 冷态第 2 次
    python tools/verify_faster_model.py qwen2.5:1.5b cold 1 standard  # 标准 JSON 全卷（balanced 等价配置）
    python tools/verify_faster_model.py qwen2.5:3b warm 1 short       # hybrid_short 关键词化全卷

冷/热判定：调用前查 /api/ps，模型未驻留=冷态；驻留=热态。
脚本只负责发请求 + 落盘，不改任何配置（模型通过后端 UAA_MODEL 环境变量指定）。
"""
from __future__ import annotations

import json
import sys
import time
from datetime import datetime
from pathlib import Path

import httpx

BASE = "http://127.0.0.1:8000"
OLLAMA = "http://127.0.0.1:11434"
REPORTS = Path(__file__).resolve().parents[1] / "reports" / "verifications"


def ps_models() -> list[str]:
    try:
        r = httpx.get(f"{OLLAMA}/api/ps", timeout=5)
        r.raise_for_status()
        return [m.get("name", "") for m in r.json().get("models", [])]
    except Exception as e:
        print(f"[warn] 查 /api/ps 失败：{e}")
        return []


def main() -> None:
    model = sys.argv[1] if len(sys.argv) > 1 else "qwen2.5:1.5b"
    tag = sys.argv[2] if len(sys.argv) > 2 else "cold"
    seq = sys.argv[3] if len(sys.argv) > 3 else ""
    fmt = sys.argv[4] if len(sys.argv) > 4 else "hybrid"

    # standard = balanced 的逐字段等价配置（标准 JSON compact 全卷，不启用 hybrid 分流）
    overrides = None
    if fmt == "standard":
        overrides = {
            "compact_prompt": True, "compact_answer_format": False,
            "hybrid_answer_format": False, "use_json_format": True,
            "use_native_api": True, "num_ctx": 2048, "max_tokens": 0,
            "concurrency": 1, "chunk_size": 5,
        }
    elif fmt == "short":
        overrides = {"short_text_answer": True}
    elif fmt != "hybrid":
        print(f"[abort] 未知格式 {fmt}，可选 hybrid / standard / short")
        sys.exit(2)

    before = ps_models()
    resident = any(model.split(":")[0] in m for m in before)
    print(f"调用前 /api/ps 驻留模型：{before or '(空)'}  → 判定：{'热态' if resident else '冷态'}")

    t0 = time.perf_counter()
    with httpx.Client(timeout=600) as c:
        h = c.get(f"{BASE}/health").json()
        startup_warmup = h.get("startup_warmup")
        print(f"后端 health：model={h.get('model')} provider={h.get('provider')} ollama_ok={h.get('local_ollama_reachable')}")
        if startup_warmup:
            print(f"启动预热：{startup_warmup}")
        if h.get("model") != model:
            print(f"[abort] 后端当前模型 {h.get('model')} != 目标 {model}，请用 UAA_MODEL={model} 启动后端")
            sys.exit(2)
        body = {"volume": 60, "source": "volume60", "warmup": True}
        if overrides:
            body["overrides"] = overrides
        r = c.post(f"{BASE}/speed/verify", json=body)
        r.raise_for_status()
        verify = r.json()
    wall = round(time.perf_counter() - t0, 2)

    payload = {
        "wall_s": wall,
        "model": model,
        "format": fmt,
        "state": "warm" if resident else "cold",
        "state_signal": "warmup_ms_excluded >= 15000ms 视为冷态；此处以调用前 /api/ps 驻留为准",
        "ps_before": before,
        "startup_warmup": startup_warmup,
        "measured_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "verify": verify,
    }
    REPORTS.mkdir(parents=True, exist_ok=True)
    safe = model.replace(":", "_").replace(".", "_")
    name = f"faster_{safe}_{tag}" + (f"_{seq}" if seq else "") + (f"_{fmt}" if fmt != "hybrid" else "")
    if fmt == "short":
        name = "hybrid_short_" + (seq or tag)
    out = REPORTS / f"{name}.json"
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    ch = verify.get("checks", {})
    sp, ac = ch.get("speed", {}), ch.get("accuracy", {})
    m = verify.get("measurement", {})
    print("\n=== 结果 ===")
    print(f"verdict      : {verify.get('verdict')}")
    print(f"measured_s   : {sp.get('measured_s')}s / limit {sp.get('limit_s')}s (margin {sp.get('margin_s')})")
    print(f"warmup_ms    : {m.get('warmup_ms_excluded')}  [{payload['state']}]")
    print(f"throughput   : {m.get('throughput_questions_per_min')} qpm")
    print(f"accuracy     : {ac.get('measured_percent')}% ({ac.get('correct')}/{ac.get('total')})")
    print(f"chunks       : {m.get('chunks')}  missing={m.get('missing_answers')} errors={len(m.get('errors', []))}")
    print(f"wrong        : {[w.get('question_id') for w in verify.get('wrong_questions', [])]}")
    print(f"wall_s       : {wall}s (含 warmup + HTTP 往返)")
    print(f"落盘         : {out}")


if __name__ == "__main__":
    main()
