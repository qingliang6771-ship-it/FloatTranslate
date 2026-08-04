"""
UI 样式主题（QSS）
------------------------------------------------
集中管理颜色与样式，方便后续做主题切换 / 透明度调优。
"""

# 主色调（深色玻璃拟态风格）
COLORS = {
    "bg": "#1e1f26",
    "bg_light": "#2a2c36",
    "border": "#3a3d4a",
    "text": "#e6e6e6",
    "text_dim": "#9aa0aa",
    "accent": "#5b9dff",
    "accent_hover": "#7db0ff",
    "success": "#4caf82",
    "danger": "#e05a5a",
}

MAIN_QSS = f"""
/* 根容器 */
#RootFrame {{
    background-color: {COLORS['bg']};
    border: 1px solid {COLORS['border']};
    border-radius: 12px;
}}

/* 标题栏 */
#TitleBar {{
    background-color: transparent;
}}
#TitleLabel {{
    color: {COLORS['text']};
    font-size: 13px;
    font-weight: 600;
}}

/* 顶部控制按钮（关闭 / 折叠 / 设置） */
QPushButton#IconBtn {{
    background-color: transparent;
    color: {COLORS['text_dim']};
    border: none;
    border-radius: 6px;
    font-size: 15px;
    min-width: 26px;
    min-height: 26px;
}}
QPushButton#IconBtn:hover {{
    background-color: {COLORS['bg_light']};
    color: {COLORS['text']};
}}

/* 模式切换 Tab 按钮 */
QPushButton#TabBtn {{
    background-color: transparent;
    color: {COLORS['text_dim']};
    border: none;
    border-radius: 8px;
    padding: 6px 14px;
    font-size: 13px;
}}
QPushButton#TabBtn:hover {{
    color: {COLORS['text']};
}}
QPushButton#TabBtn:checked {{
    background-color: {COLORS['accent']};
    color: #ffffff;
    font-weight: 600;
}}

/* 文本编辑框 */
QTextEdit, QPlainTextEdit {{
    background-color: {COLORS['bg_light']};
    color: {COLORS['text']};
    border: 1px solid {COLORS['border']};
    border-radius: 8px;
    padding: 8px;
    font-size: 13px;
    selection-background-color: {COLORS['accent']};
}}

/* 主操作按钮 */
QPushButton#PrimaryBtn {{
    background-color: {COLORS['accent']};
    color: #ffffff;
    border: none;
    border-radius: 8px;
    padding: 8px 16px;
    font-size: 13px;
    font-weight: 600;
}}
QPushButton#PrimaryBtn:hover {{
    background-color: {COLORS['accent_hover']};
}}
QPushButton#PrimaryBtn:pressed {{
    background-color: {COLORS['accent']};
}}

/* 次级按钮 */
QPushButton#GhostBtn {{
    background-color: {COLORS['bg_light']};
    color: {COLORS['text']};
    border: 1px solid {COLORS['border']};
    border-radius: 8px;
    padding: 6px 14px;
    font-size: 12px;
}}
QPushButton#GhostBtn:hover {{
    border-color: {COLORS['accent']};
    color: {COLORS['accent']};
}}

/* 录音按钮（会议模式） */
QPushButton#RecordBtn {{
    background-color: {COLORS['success']};
    color: #ffffff;
    border: none;
    border-radius: 20px;
    padding: 8px 20px;
    font-size: 13px;
    font-weight: 600;
}}
QPushButton#RecordBtn:hover {{
    background-color: #5bc496;
}}
QPushButton#RecordBtn[recording="true"] {{
    background-color: {COLORS['danger']};
}}

/* 普通标签 */
QLabel {{
    color: {COLORS['text_dim']};
    font-size: 12px;
}}

/* 滚动区域 */
QScrollArea {{
    background-color: transparent;
    border: none;
}}
QScrollBar:vertical {{
    background: transparent;
    width: 8px;
    margin: 0;
}}
QScrollBar::handle:vertical {{
    background: {COLORS['border']};
    border-radius: 4px;
    min-height: 24px;
}}
QScrollBar::handle:vertical:hover {{
    background: {COLORS['text_dim']};
}}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
    height: 0;
}}
"""
