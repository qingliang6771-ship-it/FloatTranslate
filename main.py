"""
桌面悬浮翻译与实时会议记录工具 - 程序入口
================================================
运行方式:
    python main.py

Step 1 目标: 展示悬浮窗 UI（无边框 / 置顶 / 半透明 / 拖拽 / 折叠 / 模式切换）。
后续步骤将逐步接入翻译引擎、全局快捷键、语音识别与导出功能。
"""
import sys
from PySide6.QtWidgets import QApplication
from PySide6.QtCore import Qt

from ui.floating_window import FloatingWindow


def main():
    # 高分屏适配（Qt6 默认已开启高 DPI 缩放，这里显式设置圆形缩放策略）
    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )
    app = QApplication(sys.argv)
    app.setApplicationName("FloatTranslate")

    window = FloatingWindow()
    window.show()

    sys.exit(app.exec())


if __name__ == "__main__":
    main()
