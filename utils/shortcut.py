"""
全局快捷键监听 & 剪贴板自动监听
------------------------------------------------
- HotkeyManager：基于 pynput.GlobalHotKeys 监听全局快捷键，
  在后台线程触发；通过 Qt Signal 将事件安全地转发到 UI 主线程。
- ClipboardWatcher：可选的剪贴板轮询监听，检测到新文本时发信号。

注意（macOS）：全局键盘监听需要在
「系统设置 → 隐私与安全性 → 辅助功能 / 输入监控」中授权运行程序（终端 / Python）。
"""
from PySide6.QtCore import QObject, Signal, QTimer

try:
    from pynput import keyboard
    _PYNPUT_OK = True
except Exception:  # noqa: BLE001
    _PYNPUT_OK = False

from utils.clipboard import get_clipboard


class HotkeyManager(QObject):
    """全局快捷键管理器"""

    # 划词翻译热键被触发（在主线程发出）
    selection_triggered = Signal()
    # 显示/隐藏窗口热键被触发
    toggle_triggered = Signal()

    def __init__(self, hotkeys: dict, parent=None):
        super().__init__(parent)
        self._hotkeys = hotkeys
        self._listener = None

    def start(self) -> bool:
        """启动监听，返回是否成功。"""
        if not _PYNPUT_OK:
            print("[HotkeyManager] pynput 不可用，跳过全局快捷键。")
            return False

        mapping = {}
        sel = self._hotkeys.get("selection_translate")
        tog = self._hotkeys.get("toggle_window")
        if sel:
            mapping[sel] = lambda: self.selection_triggered.emit()
        if tog:
            mapping[tog] = lambda: self.toggle_triggered.emit()

        if not mapping:
            return False

        try:
            self._listener = keyboard.GlobalHotKeys(mapping)
            self._listener.start()
            print(f"[HotkeyManager] 已注册全局快捷键: {list(mapping.keys())}")
            return True
        except Exception as e:  # noqa: BLE001
            print(f"[HotkeyManager] 启动失败: {e}")
            return False

    def stop(self):
        if self._listener is not None:
            try:
                self._listener.stop()
            except Exception:  # noqa: BLE001
                pass
            self._listener = None


class ClipboardWatcher(QObject):
    """
    剪贴板轮询监听（自动模式可选）。
    每 interval 毫秒检查一次剪贴板，内容变化且非空时发出 changed 信号。
    """

    changed = Signal(str)

    def __init__(self, interval: int = 800, parent=None):
        super().__init__(parent)
        self._last = get_clipboard()
        self._timer = QTimer(self)
        self._timer.setInterval(interval)
        self._timer.timeout.connect(self._check)
        self._enabled = False

    def set_enabled(self, enabled: bool):
        self._enabled = enabled
        if enabled:
            self._last = get_clipboard()  # 重置基准，避免立即触发
            self._timer.start()
        else:
            self._timer.stop()

    def _check(self):
        if not self._enabled:
            return
        current = get_clipboard()
        if current and current != self._last:
            self._last = current
            self.changed.emit(current)
