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
