"""
全局配置管理模块
------------------------------------------------
使用 JSON 文件持久化用户配置（API Key、模型、快捷键、UI 透明度等）。
后续 Step 5 的设置面板会读写此模块。
"""
import json
import os
from pathlib import Path

# 配置文件存放在用户目录下的 .floattranslate 目录，避免打包后无法写入
APP_DIR = Path.home() / ".floattranslate"
APP_DIR.mkdir(parents=True, exist_ok=True)
CONFIG_PATH = APP_DIR / "config.json"

# 默认配置
DEFAULT_CONFIG = {
    # ---------- 翻译引擎 ----------
    "translate": {
        "provider": "deepseek",          # deepseek / openai / ollama / deepl
        "api_key": "",
        "base_url": "https://api.deepseek.com/v1",
        "model": "deepseek-chat",
        "source_lang": "auto",
        "target_lang": "中文",
    },
    # ---------- 语音识别 (Step 3) ----------
    "stt": {
        "engine": "faster-whisper",      # faster-whisper / cloud
        "model_size": "small",           # tiny / base / small / medium / large-v3
        "device": "cpu",                 # cpu / cuda
        "language": "auto",
        "vad_threshold": 0.01,           # 语音活动检测阈值（RMS）
        "api_key": "",                   # 云端 Whisper API Key（engine=cloud 时使用）
        "base_url": "https://api.openai.com/v1",
    },
    # ---------- 快捷键 ----------
    "hotkeys": {
        "selection_translate": "<alt>+s",     # 划词翻译
        "toggle_window": "<ctrl>+<alt>+t",    # 显示/隐藏窗口
    },
    # ---------- UI ----------
    "ui": {
        "opacity": 0.92,                 # 窗口透明度 0.3 - 1.0
        "always_on_top": True,
        "width": 380,
        "height": 480,
        "pos_x": 100,
        "pos_y": 100,
    },
}


def _deep_merge(base: dict, override: dict) -> dict:
    """递归合并配置，保证新增默认字段不会丢失。"""
    result = dict(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = _deep_merge(result[key], value)
        else:
            result[key] = value
    return result


def load_config() -> dict:
    """加载配置，若不存在则写入默认配置。"""
    if not CONFIG_PATH.exists():
        save_config(DEFAULT_CONFIG)
        return dict(DEFAULT_CONFIG)
    try:
        with open(CONFIG_PATH, "r", encoding="utf-8") as f:
            user_cfg = json.load(f)
        # 合并默认值，兼容旧配置
        return _deep_merge(DEFAULT_CONFIG, user_cfg)
    except (json.JSONDecodeError, OSError):
        return dict(DEFAULT_CONFIG)


def save_config(config: dict) -> None:
    """保存配置到磁盘。"""
    with open(CONFIG_PATH, "w", encoding="utf-8") as f:
        json.dump(config, f, ensure_ascii=False, indent=2)


# 模块级单例，全局共享
CONFIG = load_config()
