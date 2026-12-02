"""语义断句验证：token 映射零误差 + 失败降级。

跑法：python tests/verify_semantic_breaks.py
"""

from __future__ import annotations

import os
import sys
from unittest import mock

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, APP)

from subgen.resegment import (  # noqa: E402
    parse_break_indices,
    semantic_groups,
    split_tokens_by_indices,
)
from subgen.segmenter import Token, build_cues  # noqa: E402


def main() -> int:
    fails = []

    def chk(name, cond, detail=""):
        print(f"  {'PASS' if cond else 'FAIL'}  {name}" + ("" if cond else f"   {detail}"))
        if not cond:
            fails.append(name)

    print("=" * 62)
    print("语义断句 · 验证")
    print("=" * 62)

    # ---------- ① 断点解析：乱数据必须过滤 ----------
    print("\n[1] LLM 回复解析")
    cases = [
        ("3,11", 5, [3]),       # 越界过滤
        ("0,2,4", 5, [0, 2]),   # 末尾过滤
        ("2,2,1", 5, [1, 2]),   # 去重排序
        ("", 5, []),
        ("abc", 5, []),
        ("9", 5, []),
    ]
    for reply, n, expect in cases:
        got = parse_break_indices(reply, n)
        chk(f"{reply!r:10} -> {expect}", got == expect, str(got))

    # ---------- ② token 切分零丢失 ----------
    print("\n[2] token 映射")
    tk = [Token(f"字{i}", i * 1.0, i * 1.0 + 0.9) for i in range(5)]
    g = split_tokens_by_indices(tk, [1, 3])
    chk("切成 3 组", len(g) == 3, f"{len(g)}")
    chk("内容零丢失", [t.text for x in g for t in x] == [t.text for t in tk])
    # 注意：测试 token 之间有 0.1s 自然间隙，只要求不倒退
    chk("时间不倒退", g[0][-1].end <= g[1][0].start, f"{g[0][-1].end} vs {g[1][0].start}")

    # ---------- ③ 完整流程：LLM 断点保留、时间轴完整 ----------
    print("\n[3] 语义分组流程")
    text = "其实我早就知道这件事的真相只是一直没有勇气说出来罢了"
    toks = [Token(ch, i * 0.2, i * 0.2 + 0.2) for i, ch in enumerate(text)]

    with mock.patch("subgen.resegment._call_llm", return_value="6,17"):
        groups = semantic_groups(toks, api_key="fake")
    chk("拿到分组", groups is not None and len(groups) == 3,
        str(len(groups) if groups else 0))

    if groups:
        flat = [t for g2 in groups for t in g2]
        chk("所有 token 保留", len(flat) == len(toks), f"{len(flat)} vs {len(toks)}")
        chk("文本顺序不变", "".join(t.text for t in flat) == text)
        chk("末端时间不变", abs(flat[-1].end - toks[-1].end) < 1e-6)

        # 语义模式下规则只折行、不切分
        cues = []
        for g2 in groups:
            cues.extend(build_cues(
                g2, max_line_width=30, max_lines=2,
                max_dur=7.0, min_dur=1.0, no_split=True,
            ))
        chk("规则未再切分", len(cues) == len(groups), f"{len(cues)} vs {len(groups)}")

    # ---------- ④ 失败降级 ----------
    print("\n[4] 异常降级")
    with mock.patch("subgen.resegment._call_llm",
                    side_effect=RuntimeError("net error")):
        r = semantic_groups(toks, api_key="fake")
    chk("网络失败返回 None", r is None, str(r))

    with mock.patch("subgen.resegment._call_llm", return_value="乱码"):
        r = semantic_groups(toks, api_key="fake")
    chk("无效回复返回 None", r is None, str(r))

    # ---------- ⑤ 超长文本不能丢尾巴 ----------
    print("\n[5] 长文本保护")
    long_toks = [Token(ch, i * 0.1, i * 0.1 + 0.1) for i, ch in enumerate("字" * 650)]
    # 前 600 token 送 LLM，每 ~50 字一个断点（合理的语义粒度）
    breaks = ",".join(str(i) for i in range(49, 600, 50))
    with mock.patch("subgen.resegment._call_llm", return_value=breaks):
        g2 = semantic_groups(long_toks, api_key="fake")
    chk("超长仍返回分组", g2 is not None)
    if g2:
        flat2 = [t for x in g2 for t in x]
        chk("650 token 一个不少", len(flat2) == 650, f"{len(flat2)}")

    print("\n" + "=" * 62)
    if fails:
        print(f"失败 {len(fails)} 项：{', '.join(fails)}")
        return 1
    print("全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
