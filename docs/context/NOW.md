# 当前交接

[项目索引](../../PROJECT_INDEX.md) · [历史索引](history/README.md)

## 当前基线

2026-12-29，工作分支 `feat/colleague-v332-port`，基线 `20d4cca`（V3.63）。本地开发版套件 **`V3.68`**、钻带 **`V1.36`**、金面积 **`V1.16`**、单体图 **`V1.37`**、贴片图 **`V1.63`**，采集器沿用 **`V1.10`**。各工具版本见[工具清单](../../README.md#工具清单)。独立机台在断网副本试装，未改宿主 Genesis、F10 或生产配置，未发布。Python 3.12 迁移第 05 阶段 S01 尚未放行，历史 S01 逐轮明细已归档至[版本档案](history/releases.md#版本变更记录)与[S01 合成联测](history/s01_20261228.md)。

- **开发进展**
  - V3.67 在[导出钻带 V1.36](../../specs/output_drl.md#双面板扩样核验)补齐 8 件常规双面板的同径 Via、同声明分刀、实测圆孔、钻字和拼版取证，保留 LT 默认及原核验。V3.66 首轮扩样盲测 20/30。本版打包 Runner 在[断网副本回归](../../specs/output_drl.md#第七阶段隔离验证结果)中通过 116 件，含前版 88 件及扩样 28 件。新增 8 件双轴涨缩对照也全部通过，试验机台已撤回。扩样剩余 2 件与更早 3 件均未复跑。未在生产工作站安装或切换。
  - V3.67 / V1.36 [冻结版新增三十件盲测](../../specs/output_drl.md#冻结版新增三十件盲测)首次交付 21 件，均与本次源图相符。20 件与历史逐字节一致，P935 仅差用户另加的 6 个尾孔，差异已解释。其余 9 件拒交。已撤回试验机台，结果不覆盖 V3.68 安装版。
  - `ce4f9e0`（V3.57）：完成拼板钻带核验（V1.29）与[离线复核](../../specs/output_drl.md#分级与离线复核)，加强[当前页保护](MAP.md#调用链)及半圆/线性分离现场保护。[104 批拼板复验](history/s01_20261228.md#v357-拼板复验)中 73 批交付、18 批清孔前停止、13 批清孔后隔离；新直槽换算继续人工复核，[分离线性铜皮](../../specs/linear_separate.md)维持生产停用。
  - `a7eefeb`：新增工程离线工具链（[诊断分诊](../../scripts/triage_diag.py)、[分支开发包审计](../../scripts/audit_branch_pack.py)、[只读 ISO 构建](../../scripts/iso_builder.py)与[Hyper-V 验收规划](../../scripts/vm_verify_runner.py)），并将 [UI 布局巡检](../../scripts/check_ui_layout.py) 纳入 [发布检查](../../scripts/check_release.py)（默认门禁增至 10 项，严格发版门禁 12 项）。
  - `cab666f` & `75f6160`（V3.58 / 采集器 V1.10）：落地档位 2 自定义换肤全矩阵 WCAG AA 对比度护栏、Qt 5 胶囊圆角钳制与默认行内芯片降噪，并将去 AI 味对比度、亲密性间距与温和降噪全量推广至 47 个 UI 文件。
  - V3.59 优化了工具窗与骨架屏的外框中心对齐定位、避让后二次外框钳位及窗体变大时的双轴越界校正（[tool_skeleton_dialog.py](../../src/xytd_cam/ui/tool_skeleton_dialog.py)、[line_check_placement.py](../../src/xytd_cam/ui/line_check_placement.py)、[compact_tool_body.py](../../src/xytd_cam/ui/compact_tool_body.py)）。
  - V3.62 本地开发版更新[钻带选择与复核](../../specs/output_drl.md)，保留同名直接覆盖和逐孔核验。见[8 张问题工单副本复测](history/drl_retest_20261228.md)。
  - V3.63 区分[钻带生成或导出失败与内容核验失败](../../specs/output_drl.md#21-校验后交付)。[金面积](../../specs/gold_area.md#4-辅助层清理与归属风险)兼容 COVERLAY 拍平层及继承属性的备份层，保留 E105 空信号备份核空保护。
  - V3.63 同步[单体图与贴片图 DXF 导出参数](../../specs/makedwg.md)（`makedwg V1.37`、`makedwg_smt V1.63`），按现场 Genesis 设置打断圆弧、以轮廓输出面并转换为填充。
- **当前验证状态**：
  - 截至 2026-12-29，已完成项目减负与稳定性优化（M1–M3）：清理根目录 2,328 个历史 `tmp*` 目录并迁移测试临时路径至 `build/test_tmp`（根目录残留 0、`git status` 72ms）；重构全量并发分片与 `--fast` 快测门禁，完整 10 项 `scripts/check_release.py`（3,485 项单元测试 + 28 窗口组合 UI 巡检）实测 **67.09s** 全绿；`scripts/lint.py --all` 升级为 500 软告警 / 650 硬上限 / 90 行函数软告警，595 个代码文件 0 阻断通过；移除 RPC/上下文底座旧双轨净减 495 行（含整删 `active_editor.py`）；工作台顶栏升级为「自动跟随 / 手动锁定 `JOB & STEP`」双态条并通过双主题离屏审美核验；31/38 工具 `load_context` 切入 `readonly_entity` 避免开窗抢跳；写入 `AGENTS.md` 底座冻结原则，沉淀 5 组 `tests/fixtures/e105_logs/` 回放用例（`tests/test_e105_log_replay.py`）与 5 阶段离线跨工具连跑脚本（`scripts/smoke_e2e_board.py`，5/5 阶段、4/4 不变量通过）。
  - 分层解耦与钻带/当前页离线复核见[分层解耦核验](history/dependencies_20261228.md)与[S01 合成联测](history/s01_20261228.md)。本机真实 Genesis E105 实机复验（`set` 加 MARK 点、`pnl` 网络检测导出 GBR、顶栏锁定实操与 10 分钟真机连跑）、实体高分屏渲染及 `main` 冻结发版另行核对。

## 下一步

- 若准备分发，须经授权后按[构建记录](RUNBOOK.md#构建与发布检查)打包，单独核验安装和回退。
- 按[风险记录](RISKS.md)和[实机清单](../../specs/release_checklist.md)在 Win10/11 x64 环境核验待发安装版。重点覆盖 47 文件 UI 改版及 5 预设×4 画布氛围高分屏渲染、骨架屏中心对齐与双轴越界校正、虚拟化图层列表焦点交互、旧入口 10004、无 Python 新装与回退、实体 F10、原生 200%、真实工单关页与跨会话复核。
- 注册原点与换向口径待工艺确认；保留半圆短线拦截，[分离线性铜皮](../../specs/linear_separate.md)暂停生产使用；金面积仅 PNL 结果可作生产依据；钻带默认 LT 不变，新增[常规双面板独立机台](../../specs/output_drl.md#常规双面板独立机台)供隔离验证。单面、真实多层、现场安装版、设备与发布授权分别核实。
