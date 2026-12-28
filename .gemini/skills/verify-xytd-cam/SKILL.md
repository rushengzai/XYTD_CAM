---
name: verify-xytd-cam
description: 驱动并验证 XYTD_CAM（PyQt5 桌面工作台、独立 Runner、安装包及 Hyper-V 断网 Genesis 2000 实机环境）的项目级验证技能。在交付任何 XYTD_CAM 工艺逻辑、UI 改动、发版打包或回归验收前调用。
---

# XYTD_CAM 项目级验证技能

> 目标：用可复现的脚本和真实运行证据（而非静态阅读或口头确认）证明 XYTD_CAM 改动正确且无回归。

## 1. Doctor（只读环境预检，遇异常先跑）

在仓库根 `D:\XYTD_CAM` 运行：

```powershell
.\.venv312\Scripts\python.exe scripts/vm_verify_runner.py --doctor
.\.venv312\Scripts\python.exe scripts/check_release.py --skip-tests
```

通过判据：
- 64 位 Python 3.12（`.venv312\Scripts\python.exe`，回退 `py -3.12`）可用；
- `check_release.py --skip-tests` 全部 8 项静态与契约门禁 `[PASS]`；
- 宿主未误修改 `C:\genesis\e105\`，且 `hyperv-isolated-testing` 预检脚本路径就绪。

## 2. Launch & Isolate（隔离启动）

- **离线预览/无头渲染（宿主机安全直跑，不碰 Genesis、不抢焦点）**：
  必须设置 `QT_QPA_PLATFORM=offscreen` 并通过临时 `XYTD_THEME_PREFS_PATH` 隔离用户主题配置，严禁污染本机配置。
- **Hyper-V 断网实机（涉及 Genesis E105、安装卸载、F10 唤起、原稿/钻带实算）**：
  严格遵循 [hyperv-isolated-testing](file:///C:/Users/Administrator/.gemini/config/skills/hyperv-isolated-testing/SKILL.md)：核对 VM GUID/磁盘链/全网卡无交换机 → 单操作者串行控机 → 用 `scripts/vm_verify_runner.py --pack-media` 制作只读样本介质并校验 SHA256。

## 3. Drive（分层验证驱动）

### A. L2 离线全量门禁与 UI 几何巡检（必跑）

```powershell
$env:PYTHONPATH="src"
.\.venv312\Scripts\python.exe -m unittest discover -s tests
.\.venv312\Scripts\python.exe scripts/check_ui_layout.py --json
.\.venv312\Scripts\python.exe scripts/check_release.py
```

如需分层视觉验收，追加 `--dump-screenshots <临时证据目录>` 导出双分辨率（`1600x900` / `960x520`）与浅/深主题截图，交轻量子智能体初筛、主 Agent 复核核心主视图。

### B. 发版产物校验（改依赖/打包/发版必跑）

```powershell
.\.venv312\Scripts\python.exe scripts/check_release.py --check-dist --build-record <build_record.json>
```

核实四件产物（`Setup`、`XYTD_Dock.exe`、`XYTD_Runner.exe`、`XYTD_Recorder.exe`）PE 子系统、CArchive、SHA256 及 Runner `--self-check` / `--check-geometry` 返回单行 `OK`。

### C. Hyper-V 断网实机批跑（涉及工艺与发版必跑）

1. 按改动模块在 `features/` 验收地图中选择受影响路径；
2. 挑选 2–3 个只读样本（常规 + 边界 + 异常），打包介质并记录 `manifest.json`；
3. 1–2 次集中命令完成实机运行、回执 JSON 与截屏采集；
4. 用 `scripts/vm_verify_runner.py --collect-evidence --evidence-dir <dir>` 校验回执完整性。

## 4. Evidence（证据标准与交付口径）

- **真实路径原则**：不得用内部 setter 绕过 RPC/协议校验；进程启动和退出码 0 不等于业务通过，必须核对真实业务回执、输出文件图元/孔数/名称及副作用。
- **交付表必须分两栏**：
  - `Proven`：列出实际跑过的命令、测试数、样本编号、截图路径与业务回执摘要；
  - `Skipped`：明确列出未触达项（如未进真实 Genesis、未测双屏原生 200% DPI）及原因，严禁静默跳过。

## 5. Cleanup（善后红线）

- 仅清理本次创建的临时目录、临时偏好与测试介质；**严禁删除证据目录中的回执与截图**；
- 虚拟机实测结束后按业务方式退出工作台、弹出测试 ISO、核对 VM 恢复至测试前状态（`Saved`/`Off`）；
- 严禁触碰仓库中无关未提交改动或删除客户公共盘原件。

## 6. Feature Map（维护型验收地图）

验收各功能模块时，按需查阅并同步维护：
- [features/README.md](features/README.md)（索引与驱动约定）
- [features/line-check.md](features/line-check.md)（线宽线距检测与虚拟标尺）
- [features/makedwg.md](features/makedwg.md)（生成单体图与贴片图）
- [features/output-drl.md](features/output-drl.md)（钻带导出、清孔与内容核验）
