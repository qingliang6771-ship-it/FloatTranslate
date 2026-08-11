"""
长文本切分器 TextSplitter
------------------------------------------------
当输入文本较长时，单次提交给大模型 API 容易超时或响应缓慢，
造成 UI「视觉假死」。本模块把长文本按语义边界（段落 > 句子）
切割为多个 sub-chunk，供 TranslateWorker 分批 / 流式提交。

设计要点：
- 优先按空行分段（``\\n\\n``），保持段落完整；
- 段落仍超长时，按中英文句末标点（。！？.!?；;）二次切分；
- 单句仍超长（极端情况，如无标点长串）时，按硬长度兜底切分；
- 切分结果不丢字符：拼接所有 chunk == 原文（去掉纯空白段的差异忽略）。
"""
from __future__ import annotations

import re
from typing import List

# 句末标点（中英文），用于段内二次切分
_SENTENCE_END = "。！？!?；;"
# 用于按句切分的正则：在句末标点后切开（保留标点）
_SENTENCE_RE = re.compile(r"[^。！？!?；;]*[。！？!?；;]|[^。！？!?；;]+")


class TextSplitter:
    """长文本切分器。

    参数
    ----
    max_chars: 单个 chunk 的目标最大字符数（默认 800）。
    hard_max: 硬上限，防止极端无标点长串（默认 = max_chars * 1.5）。
    """

    def __init__(self, max_chars: int = 800, hard_max: int | None = None):
        self.max_chars = max(50, int(max_chars))
        self.hard_max = int(hard_max) if hard_max else int(self.max_chars * 1.5)

    # ---------------- 对外入口 ----------------
    def split(self, text: str) -> List[str]:
        """把文本切成若干 chunk。短文本直接返回单元素列表。"""
        text = text or ""
        if len(text.strip()) == 0:
            return []
        if len(text) <= self.max_chars:
            return [text]

        chunks: List[str] = []
        buf = ""

        # 1) 先按段落（空行）拆分，尽量保持段落完整
        paragraphs = re.split(r"(\n\s*\n)", text)  # 保留分隔符
        for part in paragraphs:
            if not part:
                continue
            # 段落本身超长 → 再按句子拆
            if len(part) > self.max_chars:
                # 先把 buffer 中已有内容 flush
                if buf:
                    chunks.append(buf)
                    buf = ""
                chunks.extend(self._split_paragraph(part))
                continue

            # 尝试把该段并入当前 buffer
            if len(buf) + len(part) <= self.max_chars:
                buf += part
            else:
                if buf:
                    chunks.append(buf)
                buf = part

        if buf:
            chunks.append(buf)

        # 清理：去掉纯空白 chunk（但保留内容 chunk 的原样）
        return [c for c in chunks if c.strip()]

    # ---------------- 内部：段内按句切分 ----------------
    def _split_paragraph(self, paragraph: str) -> List[str]:
        chunks: List[str] = []
        buf = ""
        for sentence in _SENTENCE_RE.findall(paragraph):
            if not sentence:
                continue
            # 单句超硬上限 → 硬切
            if len(sentence) > self.hard_max:
                if buf:
                    chunks.append(buf)
                    buf = ""
                chunks.extend(self._hard_split(sentence))
                continue

            if len(buf) + len(sentence) <= self.max_chars:
                buf += sentence
            else:
                if buf:
                    chunks.append(buf)
                buf = sentence

        if buf:
            chunks.append(buf)
        return chunks

    # ---------------- 内部：无标点长串兜底硬切 ----------------
    def _hard_split(self, s: str) -> List[str]:
        return [s[i:i + self.max_chars] for i in range(0, len(s), self.max_chars)]


__all__ = ["TextSplitter"]
