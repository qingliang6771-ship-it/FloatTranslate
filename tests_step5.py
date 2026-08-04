"""Step 5 集成测试：设置面板加载/保存 + 主窗口应用配置。"""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication
from config.settings import CONFIG, load_config, CONFIG_PATH
from ui.settings_dialog import SettingsDialog, PROVIDER_PRESETS
from ui.floating_window import FloatingWindow

app = QApplication.instance() or QApplication([])

# 1) 对话框能从 CONFIG 载入
dlg = SettingsDialog()
assert dlg.t_provider.currentText() == CONFIG["translate"]["provider"]
assert abs(dlg.u_opacity.value() - CONFIG["ui"]["opacity"]) < 1e-6
print("SettingsDialog 载入: 通过")

# 2) provider 联动预设
dlg.t_provider.setCurrentText("ollama")
assert dlg.t_base_url.text() == PROVIDER_PRESETS["ollama"][0]
assert dlg.t_model.text() == PROVIDER_PRESETS["ollama"][1]
print("provider 预设联动: 通过")

# 3) 保存写回 CONFIG + 磁盘 + 信号
captured = {}
dlg.settings_saved.connect(lambda cfg: captured.update({"cfg": cfg}))
dlg.t_provider.setCurrentText("mock")
dlg.t_target.setText("English")
dlg.s_vad.setValue(0.05)
dlg.u_opacity.setValue(0.75)
dlg.u_on_top.setChecked(False)
dlg.h_selection.setText("<alt>+d")
dlg._on_save()

assert CONFIG["translate"]["provider"] == "mock"
assert CONFIG["translate"]["target_lang"] == "English"
assert abs(CONFIG["stt"]["vad_threshold"] - 0.05) < 1e-6
assert abs(CONFIG["ui"]["opacity"] - 0.75) < 1e-6
assert CONFIG["ui"]["always_on_top"] is False
assert CONFIG["hotkeys"]["selection_translate"] == "<alt>+d"
assert "cfg" in captured
print("保存写回 CONFIG + 信号: 通过")

# 磁盘持久化
disk = load_config()
assert disk["translate"]["target_lang"] == "English"
assert abs(disk["ui"]["opacity"] - 0.75) < 1e-6
print("磁盘持久化: 通过")

# 4) 主窗口能接受配置应用（透明度/置顶/快捷键重载不抛异常）
win = FloatingWindow()
win._apply_settings(CONFIG)
assert abs(win.windowOpacity() - 0.75) < 1e-2
print("主窗口 _apply_settings: 通过")
try:
    win.hotkey_manager.stop()
except Exception:
    pass

print("ALL STEP5 PASS")
