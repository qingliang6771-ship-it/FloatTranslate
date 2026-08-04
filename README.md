# 🌐 FloatTranslate · 桌面悬浮翻译与实时会议记录工具

一款轻量级、常驻桌面的悬浮小工具，集成 **划词/剪贴板翻译** 与 **实时会议收音双语字幕** 两大能力。基于 **Python + PySide6** 构建，支持接入大模型翻译 API（DeepSeek / OpenAI / Ollama / DeepL）与本地 **Faster-Whisper** 语音识别。

---

## ✨ 功能规划

| 模块 | 说明 | 状态 |
|------|------|------|
| 悬浮窗 UI | 无边框、置顶、半透明、可拖拽、双击折叠 | ✅ Step 1 |
| 划词/剪贴板翻译 | 全局快捷键抓取选中文本，粘贴长文翻译 | ✅ Step 2 |
| 实时会议收音 | 麦克风/系统音频录制 + Faster-Whisper 转写 | ✅ Step 3 |
| 双语字幕 & 导出 | 实时双语滚动字幕，导出 Markdown/TXT/JSON 纪要 | ✅ Step 4 |
| 设置面板 & 打包 | API/模型/快捷键配置，PyInstaller 打包 | ✅ Step 5 |

---

## 📁 目录结构

```
FloatTranslate/
├── main.py                  # 程序入口
├── requirements.txt         # 依赖清单
├── README.md
├── .gitignore
│
├── config/                  # 配置管理
│   ├── __init__.py
│   └── settings.py          # JSON 配置读写（API Key / 快捷键 / UI）
│
├── ui/                      # 界面层
│   ├── __init__.py
│   ├── styles.py            # QSS 主题样式
│   ├── floating_window.py   # 悬浮窗主窗口（拖拽/折叠/置顶/Tab）
│   ├── clipboard_panel.py   # 剪贴板/划词翻译面板
│   └── meeting_panel.py     # 会议收音双语字幕面板
│
├── core/                    # 业务逻辑层（后续步骤填充）
│   ├── __init__.py
│   ├── translator.py        # 翻译引擎抽象层（Step 2）
│   ├── hotkey.py            # 全局快捷键 & 划词抓取（Step 2）
│   ├── recorder.py          # 音频录制（Step 3）
│   ├── stt.py               # Faster-Whisper 转写（Step 3）
│   └── exporter.py          # 会议纪要导出（Step 4）
│
└── utils/                   # 通用工具
    ├── __init__.py
    └── helpers.py
```

---

## 🚀 快速开始（Step 1：体验悬浮窗）

### 1. 创建虚拟环境（推荐）

```bash
cd FloatTranslate
python3 -m venv venv
source venv/bin/activate        # Windows: venv\Scripts\activate
```

### 2. 安装依赖

Step 1 仅需 PySide6，即可查看 UI 效果：

```bash
pip install PySide6
# 或安装全部依赖：
# pip install -r requirements.txt
```

### 3. 运行

```bash
python main.py
```

---

## 🖱 交互说明

- **拖拽移动**：按住顶部标题栏拖动
- **折叠/展开**：双击标题栏，或点击右上角 `—` 按钮
- **模式切换**：点击 `📋 剪贴板/划词` 或 `🎙 会议收音` Tab
- **关闭**：点击右上角 `✕`（会自动保存窗口位置到 `~/.floattranslate/config.json`）

---

## 🗺 开发路线图

- [x] **Step 1**：项目基础搭建 & 悬浮 UI 界面
- [x] **Step 2**：翻译引擎抽象层 & 粘贴/划词功能
- [x] **Step 3**：实时语音收音与转写（Faster-Whisper）
- [x] **Step 4**：会议实时双语字幕与 Markdown/TXT/JSON 导出
- [x] **Step 5**：设置面板与 PyInstaller 打包

### Step 5 功能明细
- **设置面板**（右上角 ⚙）：QTabWidget 分组，覆盖翻译 / 语音识别 / 快捷键 / 界面
  - 翻译：Provider（deepseek / openai / ollama / mock）、Base URL、API Key、Model、源/目标语言，切换 Provider 自动填充推荐预设
  - 语音：引擎、Whisper 模型大小、设备（cpu/cuda）、识别语言、VAD 阈值、云端 STT 配置
  - 快捷键：pynput 风格字符串自定义（划词翻译 / 显示隐藏窗口）
  - 界面：窗口不透明度、始终置顶开关
- **即时生效**：保存后无需重启，自动应用透明度/置顶、重注册全局快捷键、重载翻译引擎
- **配置持久化**：写入 `~/.floattranslate/config.json`，`_deep_merge` 兼容旧配置
- **一键打包**：`build.py` 封装 PyInstaller，自动收集 PySide6/faster-whisper/sounddevice/pynput 依赖

### Step 4 功能明细
- 实时**双语字幕**：STT 出稿即显示原文，译文经独立翻译线程异步回填
- **显示模式**切换：双语对照 / 仅译文 / 仅原文
- **智能自动滚动**：默认置底；上滑浏览历史时自动暂停，回到底部恢复
- **开始/停止 + 暂停/继续**收音，实时音量条反馈
- **导出纪要**：Markdown / TXT / JSON（含时间戳、原文、译文、时长统计）
- **一键复制**全部记录到剪贴板
- 翻译流水线（`audio/pipeline.py`）后台队列串行消费，天然限流，避免打爆 API

---

## 📦 打包为可执行程序（Step 5）

```bash
pip install pyinstaller
python build.py                 # 默认单文件（--onefile）
python build.py --onedir        # 目录模式，启动更快、便于排错
python build.py --clean         # 先清理 build/ dist/ 再打包
```

产物位于 `dist/`：
- macOS → `FloatTranslate.app` / 单文件二进制
- Windows → `FloatTranslate.exe`

> **macOS 权限**：首次运行需在「系统设置 → 隐私与安全性」中授权
> **麦克风**（录音）与**辅助功能 / 输入监控**（全局快捷键与划词）。
> 图标：将 `assets/icon.icns`（mac）或 `assets/icon.ico`（win）放入项目即自动使用。

---

## ⚙️ 技术栈

- **GUI**：PySide6
- **快捷键/剪贴板**：pynput、pyperclip
- **语音**：sounddevice、faster-whisper
- **翻译**：统一大模型适配层（requests / httpx）
- **存储**：JSON（配置）+ SQLite（历史，规划中）
