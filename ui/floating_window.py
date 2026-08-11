"""
桌面悬浮窗主窗口
------------------------------------------------
核心特性：
  - 无边框 (FramelessWindowHint)
  - 始终置顶 (WindowStaysOnTopHint)
  - 半透明背景 (WA_TranslucentBackground)
  - 自定义标题栏拖拽移动
  - 双击标题栏折叠/展开
  - 模式切换 Tab（剪贴板 / 会议）
"""
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QPushButton, QLabel,
    QFrame, QStackedWidget, QButtonGroup
)
from PySide6.QtCore import Qt, QPoint

from config.settings import CONFIG, save_config
from ui.styles import MAIN_QSS
from ui.clipboard_panel import ClipboardPanel
from ui.meeting_panel import MeetingPanel
from ui.settings_dialog import SettingsDialog
from utils.shortcut import HotkeyManager, ClipboardWatcher
from utils.clipboard import grab_selected_text


class FloatingWindow(QWidget):
    """主悬浮窗"""

    def __init__(self):
        super().__init__()
        self._drag_pos = None          # 记录拖拽偏移
        self._collapsed = False        # 折叠状态
        self._expanded_height = CONFIG["ui"]["height"]

        self._init_window()
        self._build_ui()
        self.setStyleSheet(MAIN_QSS)
        self._init_hotkeys()
        self._init_clipboard_watcher()

    # ---------------- 全局快捷键 ----------------
    def _init_hotkeys(self):
        self.hotkey_manager = HotkeyManager(CONFIG["hotkeys"])
        self.hotkey_manager.selection_triggered.connect(self._on_selection_hotkey)
        self.hotkey_manager.toggle_triggered.connect(self._on_toggle_hotkey)
        self.hotkey_manager.start()

    def _on_selection_hotkey(self):
        """划词翻译热键：抓取选中文本 → 切到剪贴板模式 → 自动翻译。"""
        text = grab_selected_text()
        if not text.strip():
            return
        self.clipboard_tab.setChecked(True)
        self._switch_mode(0)
        if self._collapsed:
            self.toggle_collapse()
        self.show()
        self.raise_()
        self.activateWindow()
        self.clipboard_panel.set_source_text(text, auto_translate=True)

    def _on_toggle_hotkey(self):
        """显示/隐藏窗口热键。"""
        if self.isVisible():
            self.hide()
        else:
            self.show()
            self.raise_()
            self.activateWindow()

    # ---------------- 剪贴板自动监听 ----------------
    def _init_clipboard_watcher(self):
        self.clipboard_watcher = ClipboardWatcher(interval=800)
        self.clipboard_watcher.changed.connect(self._on_clipboard_changed)
        # 与剪贴板面板的“自动翻译”开关联动
        self.clipboard_panel.auto_check.toggled.connect(
            self.clipboard_watcher.set_enabled
        )

    def _on_clipboard_changed(self, text: str):
        # 仅在剪贴板模式且开关开启时触发
        if not self.clipboard_panel.auto_check.isChecked():
            return
        self.clipboard_tab.setChecked(True)
        self._switch_mode(0)
        self.clipboard_panel.set_source_text(text, auto_translate=True)


    # ---------------- 窗口属性 ----------------
    def _init_window(self):
        flags = Qt.FramelessWindowHint | Qt.Tool
        if CONFIG["ui"]["always_on_top"]:
            flags |= Qt.WindowStaysOnTopHint
        self.setWindowFlags(flags)
        self.setAttribute(Qt.WA_TranslucentBackground)

        ui = CONFIG["ui"]
        self.resize(ui["width"], ui["height"])
        self.move(ui["pos_x"], ui["pos_y"])
        self.setWindowOpacity(ui["opacity"])

    # ---------------- UI 构建 ----------------
    def _build_ui(self):
        # 外层布局（透明），内部用带圆角背景的 RootFrame
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        self.root = QFrame()
        self.root.setObjectName("RootFrame")
        outer.addWidget(self.root)

        root_layout = QVBoxLayout(self.root)
        root_layout.setContentsMargins(12, 10, 12, 12)
        root_layout.setSpacing(10)

        root_layout.addWidget(self._build_title_bar())
        root_layout.addWidget(self._build_tab_bar())

        # 内容区（可折叠）
        self.stack = QStackedWidget()
        self.clipboard_panel = ClipboardPanel()
        self.meeting_panel = MeetingPanel()
        self.stack.addWidget(self.clipboard_panel)   # index 0
        self.stack.addWidget(self.meeting_panel)     # index 1
        root_layout.addWidget(self.stack)

    def _build_title_bar(self) -> QWidget:
        bar = QWidget()
        bar.setObjectName("TitleBar")
        bar.setFixedHeight(30)
        # 标题栏用于拖拽 & 双击折叠
        bar.mousePressEvent = self._title_mouse_press
        bar.mouseMoveEvent = self._title_mouse_move
        bar.mouseReleaseEvent = self._title_mouse_release
        bar.mouseDoubleClickEvent = self._title_double_click

        layout = QHBoxLayout(bar)
        layout.setContentsMargins(4, 0, 0, 0)
        layout.setSpacing(4)

        title = QLabel("🌐 FloatTranslate")
        title.setObjectName("TitleLabel")

        self.collapse_btn = QPushButton("—")
        self.collapse_btn.setObjectName("IconBtn")
        self.collapse_btn.setToolTip("折叠 / 展开")
        self.collapse_btn.clicked.connect(self.toggle_collapse)

        self.settings_btn = QPushButton("⚙")
        self.settings_btn.setObjectName("IconBtn")
        self.settings_btn.setToolTip("设置")
        self.settings_btn.clicked.connect(self._open_settings)

        self.close_btn = QPushButton("✕")
        self.close_btn.setObjectName("IconBtn")
        self.close_btn.setToolTip("关闭")
        self.close_btn.clicked.connect(self._on_close)

        layout.addWidget(title)
        layout.addStretch()
        layout.addWidget(self.settings_btn)
        layout.addWidget(self.collapse_btn)
        layout.addWidget(self.close_btn)
        return bar

    def _build_tab_bar(self) -> QWidget:
        self.tab_bar = QWidget()
        layout = QHBoxLayout(self.tab_bar)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)

        self.clipboard_tab = QPushButton("📋 剪贴板/划词")
        self.clipboard_tab.setObjectName("TabBtn")
        self.clipboard_tab.setCheckable(True)
        self.clipboard_tab.setChecked(True)

        self.meeting_tab = QPushButton("🎙 会议收音")
        self.meeting_tab.setObjectName("TabBtn")
        self.meeting_tab.setCheckable(True)

        group = QButtonGroup(self)
        group.setExclusive(True)
        group.addButton(self.clipboard_tab)
        group.addButton(self.meeting_tab)

        self.clipboard_tab.clicked.connect(lambda: self._switch_mode(0))
        self.meeting_tab.clicked.connect(lambda: self._switch_mode(1))

        layout.addWidget(self.clipboard_tab)
        layout.addWidget(self.meeting_tab)
        layout.addStretch()
        return self.tab_bar

    # ---------------- 设置面板 ----------------
    def _open_settings(self):
        dlg = SettingsDialog(self)
        dlg.settings_saved.connect(self._apply_settings)
        dlg.exec()

    def _apply_settings(self, cfg: dict):
        """保存设置后即时生效：UI 透明度/置顶、快捷键重注册、引擎重载。"""
        # 1) UI 透明度
        self.setWindowOpacity(cfg["ui"]["opacity"])

        # 2) 置顶开关（需重设 flags 后重新 show）
        was_visible = self.isVisible()
        flags = Qt.FramelessWindowHint | Qt.Tool
        if cfg["ui"]["always_on_top"]:
            flags |= Qt.WindowStaysOnTopHint
        self.setWindowFlags(flags)
        if was_visible:
            self.show()

        # 3) 快捷键重注册
        try:
            self.hotkey_manager.stop()
        except Exception:  # noqa: BLE001
            pass
        self.hotkey_manager = HotkeyManager(cfg["hotkeys"])
        self.hotkey_manager.selection_triggered.connect(self._on_selection_hotkey)
        self.hotkey_manager.toggle_triggered.connect(self._on_toggle_hotkey)
        self.hotkey_manager.start()

        # 4) 翻译 / STT 引擎重载（面板若实现 reload_translator / reload_engine 则调用）
        for panel in (self.clipboard_panel, self.meeting_panel):
            for method in ("reload_translator", "reload_engine"):
                fn = getattr(panel, method, None)
                if callable(fn):
                    try:
                        fn()
                    except Exception as e:  # noqa: BLE001
                        print(f"[Settings] {method} 失败: {e}")


    # ---------------- 模式切换 ----------------
    def _switch_mode(self, index: int):
        self.stack.setCurrentIndex(index)

    # ---------------- 折叠 / 展开 ----------------
    def toggle_collapse(self):
        self._collapsed = not self._collapsed
        if self._collapsed:
            self._expanded_height = self.height()
            self.tab_bar.hide()
            self.stack.hide()
            self.collapse_btn.setText("▢")
            self.adjustSize()
        else:
            self.tab_bar.show()
            self.stack.show()
            self.collapse_btn.setText("—")
            self.resize(self.width(), self._expanded_height)

    # ---------------- 标题栏拖拽 ----------------
    def _title_mouse_press(self, event):
        if event.button() == Qt.LeftButton:
            self._drag_pos = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            event.accept()

    def _title_mouse_move(self, event):
        if self._drag_pos is not None and event.buttons() & Qt.LeftButton:
            self.move(event.globalPosition().toPoint() - self._drag_pos)
            event.accept()

    def _title_mouse_release(self, event):
        self._drag_pos = None
        event.accept()

    def _title_double_click(self, event):
        self.toggle_collapse()

    # ---------------- 关闭：保存窗口位置 ----------------
    def _on_close(self):
        # 停止音频线程，避免残留
        try:
            self.meeting_panel.shutdown()
        except Exception:  # noqa: BLE001
            pass
        try:
            self.hotkey_manager.stop()
        except Exception:  # noqa: BLE001
            pass
        # 停止翻译线程，避免 QThread 未退出导致崩溃
        try:
            self.clipboard_panel.stop()
        except Exception:  # noqa: BLE001
            pass
        CONFIG["ui"]["pos_x"] = self.x()

        CONFIG["ui"]["pos_y"] = self.y()
        CONFIG["ui"]["width"] = self.width()
        if not self._collapsed:
            CONFIG["ui"]["height"] = self.height()
        save_config(CONFIG)
        self.close()

    def closeEvent(self, event):
        self._on_close()
        event.accept()
