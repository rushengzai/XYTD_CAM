---
name: xytd-release
description: >-
  XYTD_CAM 标准化新模块开发、前后端协作交接与版本发布 SOP。在规划新工艺模块、
  出后端施工单、合并分支、执行发版体检、打包安装包或推送 GitHub 标签时加载。
---

# XYTD_CAM 标准研发与发版 SOP

严格遵循 `AGENTS.md` 与 `specs/genesis_pitfalls.md`，按以下 6 步闭环执行：

## 步骤 1：需求采集与规格冻结
1. 用 `dist/XYTD_Recorder_V1.1.exe` 采集 Genesis 实机操作或核对真实料号模板。
2. 逐条过一遍 `specs/genesis_pitfalls.md`（单位微米/零索引/活动 Step/层名语义/PE 红线）。
3. 在 `specs/<module>.md` 写明工艺规则、参数边界与 COM 序列；若涉及接口变更同步更新 `src/xytd_cam/ui/contracts.py`。
4. 确认 `git status` 干净后，从 `main` 切出短分支（`git checkout -b feat/<topic>` 或 `fix/<topic>`），先提交规格与契约。

## 步骤 2：后端先落（Codex 施工单）
1. 将 5 段式施工单落盘至 `%USERPROFILE%\Desktop\哈基米方案\<主题>_施工单.md`，明确只改后端代码与后端单测（不混改前端、不在脏工作区叠改）。
2. Codex 完成后，先用 `git diff` 逐行核查后端实现并运行后端单测，确认无误后独立提交后端 commit。

## 步骤 3：前端对接与无头回归
1. 前端 `src/xytd_cam/ui/*_window.py` 直接导入后端零 GUI 纯函数，严禁双写计算逻辑；所有样式走 `tokens.py`。
2. 在 `tests/test_ui_smoke.py` 补充对应窗体构建、关键状态机与版本徽章断言。

## 步骤 4：双层升版与文档同步
1. 在 `src/xytd_cam/ui/tokens.py` 仅递增受影响模块的 `MODULE_VERSIONS` 与套件 `APP_VERSION`（未改动模块与 `RECORDER_VERSION` 保持不变）。
2. 同步更新 `README.md` 中的当前状态、变更记录、模块清单、测试总数与安装包文件名。

## 步骤 5：一键体检、打包与实机冒烟
1. 运行全量前后端回归与一键发布门禁（统一 64 位 `py -3.8`）：
   ```powershell
   $env:PYTHONPATH = "src"
   py -3.8 -m unittest discover -s tests -v
   py -3.8 scripts/check_release.py
   ```
2. 执行打包（如本次发版）：
   ```powershell
   py -3.8 scripts/build_installer.py
   py -3.8 scripts/check_release.py --check-dist
   ```
   确认 `XYTD_Runner.exe` 为 `Subsystem == 3`，`XYTD_Dock.exe` 与 `XYTD_CAM_Setup_<ver>.exe` 为 `Subsystem == 2`；确认新包无误后再清理旧版安装包。
3. 在 Genesis 固定标准回归测试料号上按 `specs/release_checklist.md` 完成 5 分钟实机冒烟，通过后再分发给产线。

## 步骤 6：合并、打标签与远程备份
1. 提交前端/文档改动，合并短分支回 `main`，打附注标签：
   ```powershell
   git tag -a <APP_VERSION> -m "XYTD_CAM <APP_VERSION> (<简述>)"
   ```
2. 征得确认后推送代码与标签至远程备份仓库：
   ```powershell
   git push origin main --tags
   ```
