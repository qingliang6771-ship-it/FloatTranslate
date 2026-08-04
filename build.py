"""
PyInstaller 打包脚本（Step 5）
------------------------------------------------
一键将 FloatTranslate 打包为单文件可执行程序：
  macOS  → dist/FloatTranslate.app（或单文件二进制）
  Windows→ dist/FloatTranslate.exe

用法：
    pip install pyinstaller
    python build.py                 # 默认打包
    python build.py --onedir        # 生成目录模式（启动更快，便于排错）
    python build.py --clean         # 清理 build/ dist/ 后再打包

关键处理：
  - --windowed / --noconsole：无控制台窗口（GUI 应用）
  - --collect-all PySide6：收集 Qt 插件、动态库、platforms 插件
  - 显式 collect faster-whisper / sounddevice / pynput 的数据与二进制
  - 图标：存在 assets/icon.icns(.ico) 时自动使用
"""
import argparse
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).parent.resolve()
APP_NAME = "FloatTranslate"
ENTRY = "main.py"


def build():
    parser = argparse.ArgumentParser()
    parser.add_argument("--onedir", action="store_true", help="目录模式（默认单文件）")
    parser.add_argument("--clean", action="store_true", help="打包前清理 build/dist")
    args = parser.parse_args()

    try:
        import PyInstaller.__main__  # noqa: F401
    except ImportError:
        print("未安装 PyInstaller，请先执行： pip install pyinstaller")
        sys.exit(1)

    if args.clean:
        for d in ("build", "dist"):
            p = ROOT / d
            if p.exists():
                shutil.rmtree(p)
                print(f"已清理 {p}")
        spec = ROOT / f"{APP_NAME}.spec"
        if spec.exists():
            spec.unlink()

    opts = [
        ENTRY,
        f"--name={APP_NAME}",
        "--windowed",              # = --noconsole，隐藏控制台
        "--noconfirm",
        "--onedir" if args.onedir else "--onefile",
        # PySide6：收集全部 Qt 插件与动态库（含 platforms 插件，避免运行时报错）
        "--collect-all=PySide6",
        # 第三方库依赖收集
        "--collect-submodules=faster_whisper",
        "--collect-data=faster_whisper",
        "--collect-all=sounddevice",
        "--collect-submodules=pynput",
        # 隐藏导入（部分动态加载的模块 PyInstaller 静态分析发现不了）
        "--hidden-import=pynput.keyboard._darwin",
        "--hidden-import=pynput.mouse._darwin",
    ]

    # 图标（可选）
    icon_icns = ROOT / "assets" / "icon.icns"
    icon_ico = ROOT / "assets" / "icon.ico"
    if sys.platform == "darwin" and icon_icns.exists():
        opts.append(f"--icon={icon_icns}")
    elif sys.platform.startswith("win") and icon_ico.exists():
        opts.append(f"--icon={icon_ico}")
    else:
        print("提示：未找到 assets/icon.(icns|ico)，将使用默认图标。")

    # macOS 权限说明：录音/输入监控需要在打包后的 Info.plist 中声明
    if sys.platform == "darwin":
        opts.append("--osx-bundle-identifier=com.floattranslate.app")

    print("PyInstaller 参数：")
    for o in opts:
        print("   ", o)

    import PyInstaller.__main__ as pyi
    pyi.run(opts)

    print("\n✅ 打包完成，产物位于 dist/ 目录。")
    if sys.platform == "darwin":
        print("   macOS：首次运行需在「系统设置 → 隐私与安全性」授权麦克风与辅助功能/输入监控。")


if __name__ == "__main__":
    build()
