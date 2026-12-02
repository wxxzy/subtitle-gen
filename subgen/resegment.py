"""语义断句：用 LLM 判断句子边界，替代纯字数/标点规则。

━━━ 为什么需要它 ━━━

规则断句（segmenter.build_cues）按「标点 + 字数 + 时长」切，
本质上不知道语义。典型问题：

    "他走进房间 看见桌上放着一封信 脸上露出了惊讶的表情"
    规则会在字数到顶时硬切，可能断在"放着|一封信"这种地方。

LLM 能理解"看见桌上放着一封信"是一个完整语义单元，切得更自然。

━━━ 核心设计：让 LLM 返回 token 序号，而不是改写文本 ━━━

早期想法是「把文本发给 LLM，让它插换行符，再映射回 token」。
否决了 —— LLM 会顺手改字/加标点，字符位置对不上，时间轴就错位了。

现在做法：
  1. 给每个 token 编号（0,1,2...），拼成 "0|其实 1|我 2|早就..."
  2. LLM 只返回「在哪些编号之后断句」，如 "3,11,19"
  3. 按编号切 token 列表 —— **零映射误差**

LLM 完全不碰文本内容，只做判断题。这也让结果极易校验：
序号越界、非数字、乱序，一律丢弃并降级到规则断句。

━━━ 失败策略 ━━━

任何异常（无 Key、网络失败、返回乱码、超时）都静默降级到
segmenter.build_cues。语义断句是增强，不是依赖 —— 没它也必须能出字幕。
"""

from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.request
from typing import List, Optional, Sequence

from .segmenter import Token


SYSTEM = """You are a subtitle segmentation assistant.

You receive a numbered token stream from speech recognition. Each token is shown as:
N|text

Your job: decide after which token numbers a subtitle line should END.

Rules:
1. Return ONLY a comma-separated list of token numbers where a sentence ends.
   Example: 3,11,19
2. Break at semantic boundaries: a complete thought, clause, or sentence.
3. Do NOT break between a word and its object, or inside a short phrase.
4. Aim for 8-24 characters per line (Chinese) / 4-10 words (Latin).
5. Never return text, explanations, or extra characters — only numbers.
6. The last token does not need to be listed (it ends automatically).
7. If the text is already short, return an empty response."""


def _resolve_api(api_key: str = "", api_base: str = "") -> tuple[str, str]:
    """复用翻译模块的 API 解析逻辑，避免两套配置漂移。"""
    from .translator import resolve_api, TranslateOptions

    base, key, _source, _local = resolve_api(
        TranslateOptions(api_key=api_key, api_base=api_base)
    )
    return base, key


def _call_llm(
    numbered: str, *, api_key: str, api_base: str, model: str, timeout: float
) -> str:
    base, key = _resolve_api(api_key, api_base)
    if not key:
        raise RuntimeError("未配置 API Key")

    payload = json.dumps({
        "model": model,
        "messages": [
            {"role": "system", "content": SYSTEM},
            {"role": "user", "content": numbered},
        ],
        "temperature": 0.1,
    }).encode("utf-8")

    req = urllib.request.Request(
        f"{base}/chat/completions",
        data=payload,
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = json.loads(r.read().decode("utf-8"))
    return data["choices"][0]["message"]["content"].strip()


def parse_break_indices(reply: str, token_count: int) -> List[int]:
    """把 LLM 回复解析成合法的断句点（token 序号）。

    只接受 0 <= i < token_count-1 的整数。
    乱序、重复、越界全部过滤 —— 宁可少断，不可错位。
    """
    if not reply:
        return []

    nums = [int(x) for x in re.findall(r"\d+", reply)]
    seen = set()
    out = []
    for n in nums:
        # 断点语义：在第 n 个 token 之后断。
        # 允许 n == token_count-1（末尾，等价于自动结束），过滤掉即可。
        if n < 0 or n >= token_count - 1:
            continue
        if n in seen:
            continue
        seen.add(n)
        out.append(n)
    return sorted(out)


def split_tokens_by_indices(
    tokens: Sequence[Token], indices: Sequence[int]
) -> List[List[Token]]:
    """按断点序号切分 token 列表（纯函数，可单测）。"""
    if not tokens:
        return []
    groups: List[List[Token]] = []
    start = 0
    for i in indices:
        if i < start or i >= len(tokens):
            continue
        # 在 i 之后断 => 切片 [start, i+1)
        groups.append(list(tokens[start:i + 1]))
        start = i + 1
    if start < len(tokens):
        groups.append(list(tokens[start:]))
    return [g for g in groups if g]


def semantic_groups(
    tokens: Sequence[Token], *, api_key: str = "", api_base: str = "",
    model: str = "deepseek-chat", timeout: float = 25.0,
    verbose: bool = False,
) -> Optional[List[List[Token]]]:
    """返回按语义分好的 token 组；任何失败返回 None（调用方降级）。

    每组是一条 cue 的原料 —— 时间轴完全来自原 token，未被改动。
    """
    usable = [t for t in tokens if (t.text or "").strip()]
    if len(usable) < 4:
        return None                      # 太短，规则断句足够

    numbered_lines = []
    for i, t in enumerate(usable):
        numbered_lines.append(f"{i}|{t.text.strip()}")
    numbered = "\n".join(numbered_lines)

    # 长文本截断保护：超长音频（40分钟）token 可能上万，
    # 全塞进 prompt 既慢又贵。只process前 600 个 token（约 10 分钟），
    # **剩余的 token 原样作为最后一组保留** —— 绝不能丢。
    limit = 600
    head = usable[:limit]
    tail = usable[limit:]
    numbered = "\n".join(f"{i}|{t.text.strip()}" for i, t in enumerate(head))

    try:
        reply = _call_llm(
            numbered, api_key=api_key, api_base=api_base,
            model=model, timeout=timeout,
        )
    except Exception as e:
        if verbose:
            print(f"[语义断句] LLM 失败，降级规则断句：{type(e).__name__}: {e}")
        return None

    idxs = parse_break_indices(reply, len(head))
    if not idxs:
        if verbose:
            print("[语义断句] LLM 未给出有效断点，降级规则断句")
        return None

    groups = split_tokens_by_indices(head, idxs)
    # ★ 被截断的后半段必须原样接回去，否则字幕会凭空消失
    if tail:
        groups.append(list(tail))

    # 质量校验：只检查 LLM 实际分出的组（不含 tail）。
    # 阈值 120 半角 = 60 汉字，是 prompt 要求（8-24字）的 2.5 倍容错。
    # 超过说明 LLM 完全没断好 —— 整批丢弃比部分采用更安全。
    from .segmenter import text_width
    for g in split_tokens_by_indices(head, idxs):
        if text_width("".join(t.text for t in g)) > 120:
            if verbose:
                print("[语义断句] 存在超长组，降级规则断句")
            return None

    if verbose:
        print(f"[语义断句] LLM 给出 {len(idxs)} 个断点，分成 {len(groups)} 条")
    return groups
