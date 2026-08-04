"""
翻译引擎抽象基类
------------------------------------------------
所有具体翻译引擎（OpenAI / DeepSeek / Ollama / DeepL 等）都应继承 BaseTranslator，
并实现 `_do_translate` 方法。基类统一处理：
  - 参数校验
  - 失败重试（指数退避）
  - 异常包装
"""
import time
from abc import ABC, abstractmethod


class TranslationError(Exception):
    """翻译过程中的统一异常类型。"""
    pass


class BaseTranslator(ABC):
    """翻译引擎抽象基类"""

    def __init__(
        self,
        target_lang: str = "中文",
        source_lang: str = "auto",
        max_retries: int = 2,
        retry_backoff: float = 1.0,
    ):
        self.target_lang = target_lang
        self.source_lang = source_lang
        self.max_retries = max_retries
        self.retry_backoff = retry_backoff

    # ---------------- 对外统一入口 ----------------
    def translate(self, text: str) -> str:
        """
        翻译文本，内置重试与异常处理。
        成功返回译文字符串；彻底失败则抛出 TranslationError。
        """
        text = (text or "").strip()
        if not text:
            return ""

        last_err = None
        for attempt in range(self.max_retries + 1):
            try:
                return self._do_translate(text)
            except Exception as e:  # noqa: BLE001
                last_err = e
                if attempt < self.max_retries:
                    # 指数退避：1s, 2s, 4s ...
                    time.sleep(self.retry_backoff * (2 ** attempt))
                    continue
                break
        raise TranslationError(
            f"翻译失败（已重试 {self.max_retries} 次）：{last_err}"
        ) from last_err

    # ---------------- 子类需实现 ----------------
    @abstractmethod
    def _do_translate(self, text: str) -> str:
        """执行单次翻译请求，失败请直接抛出异常（由基类负责重试）。"""
        raise NotImplementedError

    # ---------------- 通用工具 ----------------
    def build_prompt(self, text: str) -> str:
        """构造大模型翻译提示词。"""
        if self.source_lang and self.source_lang != "auto":
            src = f"源语言为 {self.source_lang}，"
        else:
            src = "自动识别源语言，"
        return (
            f"你是一名专业翻译。{src}请将下面的文本准确、自然地翻译成{self.target_lang}。"
            f"只输出译文本身，不要添加任何解释、标注或引号。\n\n文本：\n{text}"
        )
