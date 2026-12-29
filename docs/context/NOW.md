# 当前交接

[项目索引](../../PROJECT_INDEX.md) · [历史索引](history/README.md)

## 当前基线

2026-12-29，工作分支 `refactor/arch-consolidation`，P5 起点 `1db7762`（V3.70）。本地开发版套件 **`V3.71`**、钻带 **`V1.37`**、金面积 **`V1.16`**、单体图 **`V1.37`**、贴片图 **`V1.63`**，采集器沿用 **`V1.10`**，共注册 **38 项**工具（详见[工具清单](../../README.md#工具清单)）。独立机台与批次盘库进展及隔离工作树候选 `V1.37 B` 复盘见[机台开发专属](../../机台开发专属.md)；独立机台仅在断网副本试装，未改宿主 Genesis、F10 或生产配置，未发布。Python 3.12 迁移第 05 阶段 S01 尚未放行，历史 S01 逐轮明细与更早版本已归档至[版本档案](history/releases.md#版本变更记录)与[S01 合成联测](history/s01_20261228.md)。

- **近期开发进展**（V3.59–V3.71 逐版变更见[版本档案](history/releases.md#版本变更记录)）
  - V3.71（P5）：在 P1–P4 的[分层结构](MAP.md#源码与入口)和[四项架构门禁](../../AGENTS.md#架构分层与门禁铁律)基础上，合拢 10 组 UI 文件，更新导入与打包清单。38 项工具和独立采集器沿用 V3.70 的版本，主题、动效和交互保持原设计。当前行限见[提交检查](RUNBOOK.md#提交检查)。
  - V3.69–V3.70：钻带改用临时层隔离钻字处理，线检更新网格过滤与并发扫描。
  - `8bf3af7`（V3.68 后续）：隔离矢量图标缓存目录（`XYTD_ICON_CACHE_DIR` / `LOCALAPPDATA`），新增 `scripts/triage_diag.py --extract-replay` 诊断回放提取，并完成断网 VM 真机 E105 六工具只读验证与抓包沉淀（`tests/fixtures/e105_logs/` 扩充至 **6 组**，含 `06_vm_real_e105_pnl_readonly_and_get_units.log`）。
  - `2f1dcd1`（V3.68）：落地 M1–M3 减负与稳定性优化（清理根目录临时目录并统一测试临时路径至 `build/test_tmp`；重构并发分片与 `--fast` 快测门禁；移除 RPC/上下文底座旧双轨并删除 `active_editor.py`；工作台顶栏升级为「自动跟随 / 手动锁定 `JOB & STEP`」双态条；31/38 工具 `load_context` 切入 `readonly_entity`；新增 `scripts/smoke_e2e_board.py` 5 阶段离线跨工具连跑）。
  - `af67d67` / `c1da7d1`：重构工作台侧栏菜单项为自绘拍平 `_ToolCardButton`、修正合成假粗体并放宽行高与项间距、启用不透明滚动加速并收敛全局事件过滤。
  - `7c62536`（V3.64）：`output_tgz` 移除覆盖同名开关并默认开启导出前保存；`041829f` 统一 Genesis 上下文解析、窗口独立目标绑定与 Runner 五元组按组执行；`ac9a19e` 骨架加载窗按各功能窗尺寸自适应并延迟 180ms 按需触发。
  - `4d515fb`–`20d4cca`（V3.60–V3.63）：落地封边四模式（工具数增至 38）与实心封边直通提速、钻带选层与报错分列、金面积 COVERLAY 兼容与单体图/贴片图 DXF 导出参数同步。
  - V3.67 / V1.36 钻带独立机台在[断网副本回归](../../specs/output_drl.md#第七阶段隔离验证结果)通过 116 件、双轴涨缩 8 件及[冻结版新增三十件盲测](../../specs/output_drl.md#冻结版新增三十件盲测)首次交付 21 件（20 件与历史逐字节一致，P935 差用户另加 6 个尾孔，9 件拒交）；最新批次盘库入口（`scripts/drl_batch_entries.py`）与后续扩样记录统一维护在[机台开发专属](../../机台开发专属.md)。
- **当前验证状态**：
  - V3.71（`b2d18ab`）已完成断网 Win10（`XYTD-AUTO-W10`）P6 两轮只读验证、**Batch 1 写入级全流程实测**（`run_20261229_13/report.json`，195/195 全绿，12 张对比图，2 份 DXF，[原生日志回放库](../../tests/fixtures/e105_logs/README.md)扩至 **13 组**）与 **Batch 2 写入级全流程实测**（`batch2_runs/run_20261229_05/out/report.json`，131/131 全绿，12 张对比图，9 份导出件，覆盖 `copper_to_mesh`↔`mesh_to_copper` 大开窗与选区外保护、`surface_separate`/`smooth_copper`/`fill_gap`/`teardrop`/`chamfer`、`char_edit`、`stretch_edge`、`delete_dup_hole`/`slot_add_one`/`drill_resize` 孔距闭锁与写回/`endhole`、`output_tgz`/`output_dxf`/`output_gerber` 正常与短路拦截、`output_drl` LT 预检与洁净母盘 `10004` 阻断清理及 `gold_area`）。Batch 3（安装包全生命周期与高 DPI 多缩放体验）仍待授权 `-ResetToBaseline` 后实测，详见 [P6 实测范围](RISKS.md#p6-实测范围)。尚未正式发版。
  - V3.68 基线历史结果（不适用于 V3.71）：已完成全仓审查、未跟踪残留清理、非 `core/` 死代码/死导入/重复实现收敛及全仓文档对齐（保留 `src/xytd_cam/core/` 冻结区与钻带 1–4 阶段历史脚本）：完整 10 项 `scripts/check_release.py`（**3,477 项单元测试** + 28 窗口组合 UI 离屏巡检）**10/10 全绿**（63s），`scripts/lint.py --all` 599 个代码文件 0 阻断通过，`scripts/smoke_e2e_board.py` 5/5 阶段通过，`scripts/doc_links.py` 与 `scripts/sync_docs.py` 确定性检查 0 误差。
  - 分层解耦与钻带/当前页离线复核见[分层解耦核验](history/dependencies_20261228.md)与[S01 合成联测](history/s01_20261228.md)。本机真实 Genesis E105 实机复验（`set` 加 MARK 点、`pnl` 网络检测导出 GBR、顶栏锁定实操与 10 分钟真机连跑）、实体高分屏渲染及 `main` 冻结发版另行核对。

## 下一步

- 若准备分发，须经授权后按[构建记录](RUNBOOK.md#构建与发布检查)打包，单独核验安装和回退。
- 按[风险记录](RISKS.md)和[实机清单](../../specs/release_checklist.md)在 Win10/11 x64 环境核验待发安装版。重点覆盖 47 文件 UI 改版及 5 预设×4 画布氛围高分屏渲染、骨架屏中心对齐与双轴越界校正、虚拟化图层列表焦点交互、旧入口 10004、无 Python 新装与回退、实体 F10、原生 200%、真实工单关页与跨会话复核。
- 注册原点与换向口径待工艺确认；保留半圆短线拦截，[分离线性铜皮](../../specs/linear_separate.md)暂停生产使用；金面积仅 PNL 结果可作生产依据；钻带默认 LT 不变，新增[常规双面板独立机台](../../specs/output_drl.md#常规双面板独立机台)供隔离验证。单面、真实多层、现场安装版、设备与发布授权分别核实。
