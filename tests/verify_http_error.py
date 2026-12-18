"""验证测试连接时上游 HTTP 错误被压成人话（不再糊一坨 JSON 到界面）。

真实事故：中转服务返回 502，错误体是畸形 JSON，前端把原文直接显示，
用户看到 `{"error":{"message":"Upstream ...","type":"\\u003c..."}}`，
误以为是自己的 Key 填错了。

跑法：python tests/verify_http_error.py
"""
from __future__ import annotations

import os
import sys

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, APP)

from subgen.translator import _friendly_http_detail, test_llm_connection
from subgen.translator import TranslateOptions


CASES = [
    # (原始错误体, 期望包含的关键串, 说明)
    (
        '{"error":{"message":"Upstream service temporarily unavailable '
        '(request id: abc123)","request id: xyz456)"},'
        '"type":"\\u003c\\u003cunsupported\\u003e\\u003e","param":"","code":null}',
        "Upstream service temporarily unavailable",
        "畸形 JSON（中转实测）：抠出 message，不显示 \\u003c 乱码",
    ),
    (
        '{"error":{"message":"上游服务暂时不可用，请稍后重试"}}',
        "上游服务暂时不可用",
        "正常 JSON + 中文：中文不能被 unicode_escape 破坏",
    ),
    (
        '{"error":{"message":"Incorrect API key provided"}}',
        "Incorrect API key provided",
        "标准 OpenAI 错误体",
    ),
    (
        "Bad Gateway",
        "Bad Gateway",
        "纯文本错误原样保留",
    ),
    (
        "",
        "(无响应内容)",
        "空响应安全兜底",
    ),
]


def main() -> int:
    print("=" * 62)
    print("上游 HTTP 错误友好化 · 验证")
    print("=" * 62)
    fails = []
    for raw, expect, desc in CASES:
        out = _friendly_http_detail(raw)
        ok = expect in out and "\\u003" not in out
        print(f"  {'PASS' if ok else 'FAIL'}  {desc}")
        if not ok:
            print(f"         -> {out!r}")
            fails.append(desc)

    # 502 的 hint 应引导重试，而不是让用户改 Key
    from unittest.mock import patch
    import urllib.error

    def http502(*a, **k):
        raise urllib.error.HTTPError(
            "http://x", 502, "Bad Gateway", {},
            _bytes('{"error":{"message":"Upstream service temporarily unavailable"}}'),
        )

    def _bytes(s: str):
        class R:
            def read(self_inner):
                return s.encode("utf-8")
        return R()

    with patch("subgen.translator.post_chat", side_effect=http502):
        r = test_llm_connection(
            TranslateOptions(api_key="sk-test", api_base="https://api.example.com/v1"),
            timeout=5,
        )
    ok = (r.get("code") == 502 and "\\u003" not in r.get("error", "")
          and "重试" in r.get("hint", ""))
    print(f"  {'PASS' if ok else 'FAIL'}  502 结果带 code/hint，错误体干净")
    if not ok:
        print(f"         -> {r!r}")
        fails.append("502 结果")
    print("=" * 62)
    if fails:
        print(f"失败 {len(fails)} 项：" + ", ".join(fails))
        return 1
    print("全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
