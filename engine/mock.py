"""
Mock 翻译引擎（离线测试用）
------------------------------------------------
当用户未配置 API Key 时，用于验证 UI 交互链路（划词 → 填充 → 翻译 → 展示）。
不会发起任何网络请求。
"""
import time

from engine.base import BaseTranslator


class MockTranslator(BaseTranslator):
    """假翻译：原样回显并加标记，模拟少量延迟。"""

    def _do_translate(self, text: str) -> str:
        time.sleep(0.3)  # 模拟网络延迟
        return f"[Mock译文 → {self.target_lang}]\n{text}"

    def _do_translate_stream(self, text, on_chunk, cancelled) -> str:
        """逐字吐出，模拟大模型打字机效果，便于无 Key 时验证流式 UI。"""
        full = f"[Mock译文 → {self.target_lang}]\n{text}"
        collected = []
        for ch in full:
            if cancelled():
                from engine.base import TranslationCancelled
                raise TranslationCancelled()
            collected.append(ch)
            on_chunk(ch)
            time.sleep(0.004)  # 每字微小延迟，模拟流式
        return "".join(collected)

