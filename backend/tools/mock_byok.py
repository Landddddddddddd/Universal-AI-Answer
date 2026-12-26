"""本地 mock OpenAI 兼容端点 —— 仅用于验证 BYOK 链路，无 Key 也能跑通。

用法（在 backend/ 目录）：
    python tools/mock_byok.py            # 监听 127.0.0.1:8765
    python tools/mock_byok.py --port 9000

然后在后端配置：
    POST /config  {"provider":"byok",
                   "byok_base_url":"http://127.0.0.1:8765/v1",
                   "byok_api_key":"test",
                   "byok_model":"mock-model"}
    GET  /speed/byok/probe               # 验证可达性与请求格式
    POST /answer                         # 验证答案解析链路
    POST /config  {"provider":"ollama"}  # 切回本地

重要：mock 返回的是「格式正确但内容占位」的答案，不产生真实推理。
它的正确率与吞吐数据无任何评测意义，只用来确认：
配置切换生效、Authorization 头带上、max_tokens 传递、题目 JSON 结构、响应解析。
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.stdout.reconfigure(encoding="utf-8")


def make_content(messages: list[dict]) -> str:
    """从 user 消息里解析题目，返回结构正确但答案占位的 JSON。"""
    items: list[dict] = []
    for m in messages or []:
        if m.get("role") != "user":
            continue
        try:
            d = json.loads(m.get("content", ""))
            items = d.get("items") or d.get("questions") or []
        except Exception:
            items = []
        if items:
            break
    answers = []
    for q in items:
        opts = q.get("options") or []
        guess = opts[0].get("option_id", "A") if opts else "占位答案"
        answers.append({"question_id": q.get("question_id"),
                        "answer": [guess], "confidence": 1.0,
                        "explanation": "mock 占位，不代表真实推理"})
    if not answers:
        answers = [{"question_id": "probe1", "answer": ["A"]}]
    return json.dumps({"answers": answers}, ensure_ascii=False)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass

    def _send(self, obj, code=200):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path.rstrip("/").endswith("/models"):
            self._send({"object": "list", "data": [
                {"id": "mock-model", "object": "model", "owned_by": "local-mock"}]})
        else:
            self._send({"status": "mock-byok running",
                        "note": "仅用于链路验证，不产生真实答案"})

    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        raw = self.rfile.read(length) if length else b"{}"
        try:
            req = json.loads(raw.decode("utf-8"))
        except Exception:
            return self._send({"error": {"message": "invalid JSON"}}, 400)

        auth = self.headers.get("Authorization", "")
        model = req.get("model", "")
        max_tokens = req.get("max_tokens")
        msgs = req.get("messages", [])
        try:
            items = json.loads(msgs[-1].get("content", "{}")).get("items", [])
        except Exception:
            items = []
        print(f"[{time.strftime('%H:%M:%S')}] {self.path} model={model} "
              f"max_tokens={max_tokens} auth={'YES' if auth else 'NO'} "
              f"items={len(items)}", flush=True)

        content = make_content(msgs)
        self._send({
            "id": f"chatcmpl-mock-{int(time.time())}",
            "object": "chat.completion", "created": int(time.time()),
            "model": model or "mock-model",
            "choices": [{"index": 0,
                         "message": {"role": "assistant", "content": content},
                         "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 100, "completion_tokens": len(content),
                      "total_tokens": 100 + len(content)},
        })


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--host", default="127.0.0.1")
    a = ap.parse_args()
    srv = ThreadingHTTPServer((a.host, a.port), Handler)
    print(f"mock-byok 已启动： http://{a.host}:{a.port}/v1/chat/completions", flush=True)
    print("提醒：仅用于 BYOK 链路验证，不产生真实答案；正确率/吞吐数据无意义。", flush=True)
    print("在后端 POST /config 配置 provider=byok 后即可测试；Ctrl+C 结束。", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止。", flush=True)


if __name__ == "__main__":
    main()
