---
name: verify-xytd-cam
description: 驱动并验证 XYTD_CAM（PyQt5 桌面工作台、独立 Runner、安装包及 Hyper-V 断网 Genesis 2000 实机环境）的项目级验证技能。在交付任何 XYTD_CAM 工艺逻辑、UI 改动、发版打包或回归验收前调用。
---

# XYTD_CAM 项目级验证技能

> 目标：用可复现的脚本和真实运行证据（而非静态阅读或口头确认）证明 XYTD_CAM 改动正确且无回归。

## 1. Doctor（只读环境预检，遇异常先跑）

在仓库根 `D:\XYTD_CAM` 运行：

```powershell
.\.venv312\Scripts\python.exe scripts/vm/vm_verify_runner.py --doctor
.\.venv312\Scripts\python.exe scripts/check_release.py --skip-tests --skip-ui
```

通过判据：
- 64 位 Python 3.12（`.venv312\Scripts\python.exe`，回退 `py -3.12`）可用；
- `check_release.py --skip-tests --skip-ui` 全部 8 项静态与契约门禁 `[PASS]`；
- 宿主未误修改 `C:\genesis\e105\`，且 `hyperv-isolated-testing` 预检脚本路径就绪。

## 2. Launch & Isolate（隔离启动）

- **离线预览/无头渲染（宿主机安全直跑，不碰 Genesis、不抢焦点）**：
  必须设置 `QT_QPA_PLATFORM=offscreen` 并通过临时 `XYTD_THEME_PREFS_PATH` 隔离用户主题配置，严禁污染本机配置。
- **Hyper-V 断网实机（涉及 Genesis E105、安装卸载、F10 唤起、原稿/钻带实算）**：
  严格遵循 [hyperv-isolated-testing](file:///C:/Users/Administrator/.gemini/config/skills/hyperv-isolated-testing/SKILL.md)：
  1. 用 `scripts/vm/vm_verify_runner.py --build-iso --source <样本目录> --out-iso <临时ISO路径>` 生成只读 ISO 9660 介质与 SHA256 清单；
  2. 用 `scripts/vm/vm_verify_runner.py --plan-vm-run --vm-id <GUID> --vm-name <名称> --iso <ISO路径> --evidence-dir <证据目录> --tools <模块列表>` 生成单操作者串行批跑清单；
  3. 仅在授权的限时会话内集中执行预检 → 挂盘 → 实测 → 采证 → 弹盘与恢复 VM 状态。

## 3. Drive（分层验证驱动）

### A. L2 离线全量门禁与 UI 几何巡检（必跑）

```powershell
$env:PYTHONPATH="src"
.\.venv312\Scripts\python.exe scripts/check_release.py
```

定向仅跑 UI 布局巡检并导出分层看图 PNG：

```powershell
$env:PYTHONPATH="src"
.\.venv312\Scripts\python.exe scripts/check_ui_layout.py --json --dump-screenshots <临时证据目录>
```

### B. 发版产物校验（改依赖/打包/发版必跑）

```powershell
.\.venv312\Scripts\python.exe scripts/check_release.py --check-dist --build-record <build_record.json>
```

### C. Hyper-V 断网实机批跑与证据核验

1. 按改动模块在 `features/` 8 大验收地图中选择受影响路径；
2. 1–2 次集中命令完成实机运行、回执 JSON 与无焦点截屏采集；
3. 运行 `.\.venv312\Scripts\python.exe scripts/vm/vm_verify_runner.py --collect-evidence --evidence-dir <dir> --out-md <report.md>` 校验回执与截图完整性。

## 4. Evidence & Cleanup（证据与善后红线）

- 交付表必须分两栏：`Proven`（实际命令、通过数、样本编号、截图与业务回执摘要）与 `Skipped`（未触达环境及原因）；
- 仅清理本次创建的临时目录、临时偏好与测试 ISO，**严禁删除证据目录中的回执与截图**；
- 虚拟机实测结束后按业务方式退出工作台、弹出测试 ISO、核对 VM 恢复至测试前状态（`Saved`/`Off`）。

## 5. Feature Map（8 大高频功能验收地图）

- [features/README.md](features/README.md)（索引与驱动约定）
- [features/line-check.md](features/line-check.md) · [features/makedwg.md](features/makedwg.md) · [features/output-drl.md](features/output-drl.md) · [features/drill-resize.md](features/drill-resize.md)
- [features/slot-add-one.md](features/slot-add-one.md) · [features/copper-convert.md](features/copper-convert.md) · [features/origin-cleanup.md](features/origin-cleanup.md) · [features/exports.md](features/exports.md)
