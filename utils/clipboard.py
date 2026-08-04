"""
剪贴板 & 划词抓取工具
------------------------------------------------
- get_clipboard / set_clipboard：读写系统剪贴板
- grab_selected_text：模拟 复制快捷键 抓取当前选中文本
    * macOS 使用 Cmd+C，其他系统使用 Ctrl+C
    * 抓取后尽量还原原剪贴板内容，避免污染用户剪贴板
"""
import sys
import time

import pyperclip
from pynput.keyboard import Controller, Key

_kb = Controller()
_IS_MAC = sys.platform == "darwin"


def get_clipboard() -> str:
    """读取剪贴板文本。"""
    try:
        return pyperclip.paste() or ""
    except Exception:  # noqa: BLE001
        return ""


def set_clipboard(text: str) -> None:
    """写入剪贴板文本。"""
    try:
        pyperclip.copy(text)
    except Exception:  # noqa: BLE001
        pass


def grab_selected_text(restore: bool = True, wait: float = 0.15) -> str:
    """
    模拟复制快捷键，抓取当前系统中选中的文本。

    :param restore: 抓取后是否还原原剪贴板内容
    :param wait: 模拟复制后等待剪贴板更新的时间（秒）
    :return: 抓取到的选中文本；若无选中或失败，回退为当前剪贴板内容
    """
    old_clip = get_clipboard()

    # 先清空一个哨兵值，便于判断复制是否真的发生
    sentinel = "\x00__FT_SENTINEL__\x00"
    set_clipboard(sentinel)
    time.sleep(0.02)

    _simulate_copy()
    time.sleep(wait)

    new_clip = get_clipboard()

    # 如果剪贴板仍是哨兵值，说明没有选中文本（复制无效）
    if new_clip == sentinel or not new_clip:
        selected = ""
    else:
        selected = new_clip

    # 还原原剪贴板
    if restore:
        set_clipboard(old_clip)

    # 没抓到选中文本时，回退为原剪贴板内容
    return selected if selected else old_clip


def _simulate_copy():
    """模拟复制快捷键。"""
    mod = Key.cmd if _IS_MAC else Key.ctrl
    try:
        _kb.press(mod)
        _kb.press('c')
        _kb.release('c')
        _kb.release(mod)
    except Exception:  # noqa: BLE001
        # 释放，避免修饰键卡住
        try:
            _kb.release('c')
            _kb.release(mod)
        except Exception:  # noqa: BLE001
            pass
