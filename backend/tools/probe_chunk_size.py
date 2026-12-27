"""整卷参数对照验收（仅通过 /speed/verify 的 overrides 临时覆盖，不写配置）。

用法（backend 目录，后端已启动）：
    python tools/probe_chunk_size.py chunk8 1
    python tools/probe_chunk_size.py chunk10 1
    python tools/probe_chunk_size.py fixedtok 1
    python tools/probe_chunk_size.py chunk8_fixedtok 1

每次落盘完整响应到 reports/verifications/param_<variant>_<seq>.json。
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

VARIANTS = {
    "baseline": {},
    "chunk8": {"chunk_size": 8},
    "chunk10": {"chunk_size": 10},
    "fixedtok": {"max_tokens": 256},
    "chunk8_fixedtok": {"chunk_size": 8, "max_tokens": 256},
    "chunk10_fixedtok": {"chunk_size": 10, "max_tokens": 256},
}


def main() -> None:
    variant = sys.argv[1] if len(sys.argv) > 1 else "baseline"
    seq = sys.argv[2] if len(sys.argv) > 2 else "1"
    if variant not in VARIANTS:
        print(f"[abort] 未知变体 {variant}，可选：{list(VARIANTS)}")
        sys.exit(2)
    overrides = VARIANTS[variant]

    with httpx.Client(timeout=600) as c:
        ps = c.get(f"{OLLAMA}/api/ps", timeout=5).json()
        before = [m.get("name", "") for m in ps.get("models", [])]
        h = c.get(f"{BASE}/health").json()
        body = {"volume": 60, "source": "volume60", "warmup": True}
        if overrides:
            body["overrides"] = overrides
        t0 = time.perf_counter()
        r = c.post(f"{BASE}/speed/verify", json=body)
        r.raise_for_status()
        verify = r.json()
    wall = round(time.perf_counter() - t0, 2)

    payload = {
        "variant": variant,
        "seq": seq,
        "overrides": overrides,
        "model": h.get("model"),
        "startup_warmup": h.get("startup_warmup"),
        "ps_before": before,
        "wall_s": wall,
        "measured_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "verify": verify,
    }
    REPORTS.mkdir(parents=True, exist_ok=True)
    out = REPORTS / f"param_{variant}_{seq}.json"
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    ch = verify.get("checks", {})
    sp, ac = ch.get("speed", {}), ch.get("accuracy", {})
    m = verify.get("measurement", {})
    print(f"=== {variant} #{seq} | overrides={overrides} ===")
    print(f"verdict      : {verify.get('verdict')}")
    print(f"measured_s   : {sp.get('measured_s')}s / limit {sp.get('limit_s')}s (margin {sp.get('margin_s')})")
    print(f"warmup_ms    : {m.get('warmup_ms_excluded')}")
    print(f"accuracy     : {ac.get('measured_percent')}% ({ac.get('correct')}/{ac.get('total')})")
    print(f"chunks       : {m.get('chunks')}  missing={m.get('missing_answers')} errors={len(m.get('errors', []))}")
    print(f"config       : {json.dumps(m.get('config'), ensure_ascii=False)}")
    print(f"wrong        : {[w.get('question_id') for w in verify.get('wrong_questions', [])]}")
    print(f"wall_s       : {wall}s")
    print(f"落盘         : {out}")


if __name__ == "__main__":
    main()
