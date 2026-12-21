# 开发、验证与部署手册

[项目索引](../../PROJECT_INDEX.md) · [配置与日志](MAP.md#配置与日志) · [验证缺口](RISKS.md)

以下 PowerShell 命令从仓库根目录运行。按任务选用。本文列的是操作步骤，实际执行范围见 [当前交接](NOW.md)。安装依赖、构建、部署、修改绑定和现场写入均需相应授权。

## 环境与测试

在 Windows x64 下使用 64 位 Python 3.8.10。依赖版本见 [requirements.txt](../../requirements.txt)。仅在已授权且确认目标解释器的环境中使用 `py -3.8 -m pip install -r requirements.txt` 还原依赖，避免改动全局环境。线宽线距功能还需核对 [Shapely 加载位置](MAP.md#版本和产物)。

```powershell
$env:PYTHONPATH = "src"
py -3.8 -m unittest discover -s tests -v
py -3.8 scripts/check_release.py
```

查看用例汇总及退出码。[发布检查](../../scripts/check_release.py) 默认还会分组运行测试，并检查禁用词、版本、循环导入、Runner 的 Qt 依赖、打包隐式导入、README 路径、RPC 契约及宿主操作限制。失败时按检查名定位 [对应测试](../../tests/test_check_release.py)。

## 文档核验

1. 对照 [版本定义](../../src/xytd_cam/ui/tokens.py) 和 [工具注册](../../src/xytd_cam/modules/dock.py)，按工具 ID 核对清单中的版本、名称和分组，检查重复与遗漏。核对套件及采集器文件名。
2. 对每份变更文档，从该文件所在目录解析相对链接，分别核对文件路径和标题锚点。移动正文时，比较迁移前后的链接目标和正文，确认表格行、示例、验收范围没有丢失。
3. 查看 `git status --short` 和 `git diff --check`，单独检查新增的未跟踪文档。确认没有误改原有工作区内容。

## 离线预览

在已具备 PyQt5 的环境中选择对应窗口，关闭当前窗口后再运行下一条。预览使用 [模拟服务](../../src/xytd_cam/ui/preview.py)，可检查界面，不能证明 Genesis 操作成功。

```powershell
$env:PYTHONPATH = "src"
py -3.8 -m xytd_cam.ui.preview dock
py -3.8 -m xytd_cam.ui.preview installer
py -3.8 -m xytd_cam.ui.preview recorder
```

## 构建与发布检查

先确认 `build/` 和 `dist/` 中的目标产物可重建。默认构建共享套件、安装包和独立采集器。

```powershell
py -3.8 scripts/build_installer.py
py -3.8 scripts/check_release.py --check-dist
```

`--check-dist` 检查安装包、套件 Dock 和 Runner 的存在性及 PE 子系统。采集器需单独核对。2026-12-21 起，完整构建结束时在控制台输出一行「构建记录」。保存该行，逐项核对启用工具、版本和安装包、Dock、Runner、采集器的 SHA256。构建前后提交不同、任一检查时工作树有改动或无可用 Git 时，`source_commit` 为 `null`，不能据此认定源码版本。记录反映构建时的源码登记情况，安装后还须核实入口和执行器。分发前遵循[实机冒烟清单](../../specs/release_checklist.md)，在固定样本副本上验证受影响项与核心流程，记录安装、实机结果及发布授权。

只需单个目标时，按需选择 [打包脚本](../../scripts/build_installer.py) 的参数。

```powershell
py -3.8 scripts/build_installer.py --target recorder
py -3.8 scripts/build_installer.py --target runner
py -3.8 scripts/build_installer.py --target dock
```

## 安装与排障

- 图形安装、升级和卸载见 [安装与使用](../../README.md#安装与使用)。静默安装需管理员权限，确认安装目录与仓库、Genesis 目录分开。先把下例中的占位符和路径替换为实际值。
  ```powershell
  & ".\dist\XYTD_CAM_Setup_<APP_VERSION>.exe" --silent --install-dir D:/XYTD_CAM_App --genesis-dir C:/genesis
  ```
- F10 无响应时，核对 [安装位置、绑定和启动脚本](MAP.md#版本和产物)，重启 Genesis 后验证能唤起同一实例。先查相关日志，不手工覆盖绑定。
- 2026-12-21 起，[安装服务](../../src/xytd_cam/modules/installer.py)根据套件启动脚本识别当前目录，同一 Genesis 不能直接改装到第二目录。旧版已有多份安装时，先卸载非当前目录仅移除对应套件，保留当前 F10 和备份。卸载当前套件时，若原脚本与同名绑定可还原，保留并按提示核对 F10。缺少可还原脚本时清除指向失效启动器的绑定。用户后改的其他绑定不变。见[模拟安装测试](../../tests/test_installer.py)。
- 工单或 Step 识别异常时，核对 [Step 命名和当前日志位置](MAP.md#配置与日志)，按清单的活动上下文场景复测。钻带机台和副钻孔层问题见 [现场限制](RISKS.md#现场限制)。

## 开发调试

在授权的 Genesis 环境中，可直接运行 `.\scripts\dev_dock.cmd`。脚本先自检独立 Runner，缺失或自检失败时会尝试重新构建。开发版通过 `--dev-src` 加载当前源码，需确认使用的是目标仓库和样本。

如需开发快捷键，先用[绑定脚本](../../scripts/bind_dev_hotkey.py)的预览模式核对 Genesis 根目录和 F11。后两条分别用于绑定、解绑，按目的选用。正式版使用 F10。开发脚本须与当前源码目录、Runner 和 Python 路径生成的内容一致。遇到其他来源的同名脚本先核对路径。只有本次实际解绑且无其他开发键引用时才删除匹配的脚本。见[模拟绑定测试](../../tests/test_bind_dev_hotkey.py)。

```powershell
py -3.8 scripts/bind_dev_hotkey.py --dry-run
py -3.8 scripts/bind_dev_hotkey.py
py -3.8 scripts/bind_dev_hotkey.py --unbind
```

## 液体主题接入示例

见 [liquid_theme.py](../../src/xytd_cam/ui/liquid_theme.py)。示例中的窗口、按钮、应用样式和保存主题函数由调用方提供。

任意 PyQt5 窗口都可独立复用液体揭示动画，无需接入 CAM 业务。

```python
from xytd_cam.ui.liquid_theme import LiquidRevealConfig, LiquidThemeController

controller = LiquidThemeController(
    host=my_window,
    initial_theme="light",
    config=LiquidRevealConfig(duration_ms=1150),
    apply_theme_fn=lambda mode: apply_my_stylesheet(mode),
    on_theme_change=lambda mode: save_my_theme(mode),
)
theme_btn.clicked.connect(lambda: controller.toggle(origin_widget=theme_btn))
```
