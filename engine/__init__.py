"""
翻译引擎工厂
------------------------------------------------
根据配置创建对应的翻译引擎实例。
provider = mock / deepseek / openai / ollama（后三者共用 OpenAI 兼容协议）。
"""
from engine.base import BaseTranslator, TranslationError
from engine.mock import MockTranslator
from engine.openai_compatible import OpenAICompatibleTranslator


def create_translator(cfg: dict, **overrides) -> BaseTranslator:
    """
    根据配置字典创建翻译引擎。
    cfg 结构参考 config.settings.DEFAULT_CONFIG["translate"]。
    未配置 API Key 时自动回退到 MockTranslator，保证 UI 可用。

    :param overrides: 透传给引擎构造函数，实时字幕链路用来收紧
                      timeout / max_retries / max_tokens（见 audio/pipeline.py）。
    """
    provider = (cfg.get("provider") or "mock").lower()
    api_key = cfg.get("api_key", "")
    target_lang = cfg.get("target_lang", "中文")
    source_lang = cfg.get("source_lang", "auto")

    # 无 Key 且非 mock/ollama → 回退 mock，避免报错
    if provider in ("deepseek", "openai") and not api_key:
        return MockTranslator(target_lang=target_lang, source_lang=source_lang)

    if provider == "mock":
        return MockTranslator(target_lang=target_lang, source_lang=source_lang)

    # deepseek / openai / ollama 均走 OpenAI 兼容协议
    return OpenAICompatibleTranslator(
        api_key=api_key,
        base_url=cfg.get("base_url", "https://api.deepseek.com/v1"),
        model=cfg.get("model", "deepseek-chat"),
        target_lang=target_lang,
        source_lang=source_lang,
        **overrides,
    )


__all__ = [
    "BaseTranslator",
    "TranslationError",
    "MockTranslator",
    "OpenAICompatibleTranslator",
    "create_translator",
]
