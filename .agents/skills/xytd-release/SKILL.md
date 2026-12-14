---
name: xytd-release
description: >-
  XYTD_CAM 标准化新模块开发、前后端协作交接与版本发布 SOP。在规划新工艺模块、
  出后端施工单、合并分支、执行发版体检、打包安装包或推送 GitHub 标签时加载。
---

# XYTD_CAM 标准研发与发版 SOP

遵循 [AGENTS.md](../../AGENTS.md) 与 [specs/genesis_pitfalls.md](../../specs/genesis_pitfalls.md)，按 6 步闭环推进：

## 1. 需求采集与契约冻结
1. 用当前版本 `dist/XYTD_Recorder_<RECORDER_VERSION>.exe` 采集现场 Genesis **Trace Artifact**（日志三件套 `.zip`）或核对真实料号模板。
2. 对照 `specs/genesis_pitfalls.md` 核查不可静态检查的 Genesis 运行时行为。
3. 在 `specs/<module>.md` 冻结工艺口径、Fail-Closed 拦截条件与 COM 序列；同步更新 `src/xytd_cam/ui/contracts.py`。
4. 确认 `git status` 干净，从 `main` 切短分支（`feat/<topic>` / `fix/<topic>`）并先提交规格与契约。

## 2. 后端先落（Codex 子智能体）
1. 方案确认后直接通过 `agy-powertools_external` 派发本地 Codex 子智能体仅修改后端服务、RPC 路由、构建配置与后端单测（仅在子智能体不可用或用户指定时降级将施工单落盘桌面）。
2. Codex 完成后用 `git diff` 逐行复核改动范围、契约与单测输出，确认无误后独立提交后端 commit。

## 3. 前端对接与无头回归
1. `src/xytd_cam/ui/*_window.py` 复用后端零 GUI 纯函数与 `tokens.py` 令牌，严禁双写计算逻辑。
2. 在 `tests/test_ui_smoke.py`（及双主题联动测试 `tests/test_liquid_theme.py`）补全非模态窗口、核心交互与版本徽章回归。

## 4. 双层升版与文档同步
1. 在 `src/xytd_cam/ui/tokens.py` 仅递增受影响模块的 `MODULE_VERSIONS` 与套件 `APP_VERSION`（未改模块与 `RECORDER_VERSION` 不变）。
2. 同步更新 `README.md` 的总览版本、变更记录、模块清单、测试总数与安装包文件名。

## 5. 门禁体检、打包与实机冒烟
1. 统一使用 64 位 `py -3.8` 运行架构适应度门禁与全量回归：
   ```powershell
   $env:PYTHONPATH = "src"
   py -3.8 -m unittest discover -s tests -v
   py -3.8 scripts/check_release.py
   ```
2. 发版打包并校验产物与 PE 子系统：
   ```powershell
   py -3.8 scripts/build_installer.py
   py -3.8 scripts/check_release.py --check-dist
   ```
   确认新包无误后再清理旧版安装包。
3. 按 `specs/release_checklist.md` 在真实 Genesis 回归料号上完成实机冒烟后交付产线。

## 6. 合并、打标签与远程备份
1. 提交前端与文档改动，合并短分支回 `main`，打附注标签：
   ```powershell
   git tag -a <APP_VERSION> -m "XYTD_CAM <APP_VERSION> (<简述>)"
   ```
2. 征得确认后推送主分支与标签：`git push origin main --tags`。
