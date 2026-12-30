# 脚本索引

以下路径相对本目录。常用命令见[运行手册](../docs/context/RUNBOOK.md)。

## 发布与门禁

- 构建与发布检查用 `build_installer.py`、`check_release.py`。配套模块为 `release_guardrails.py`、`release_imports.py`、`release_carchive.py`、`release_evidence.py`。
- 源码、界面与跨工具流程检查用 `lint.py`、`check_ui_layout.py`、`smoke_e2e_board.py`。
- 文档同步、影响分析与断链检查用 `sync_docs.py`、`doc_impact.py`、`doc_links.py`。

## 虚拟机验收

- 离线核验与介质制作由 `vm/vm_verify_runner.py`、`vm/iso_builder.py` 负责。
- 第一、二批使用 `vm/vm_e2e_batch1.py`、`vm/vm_e2e_batch2.py`，通用和第二批夹具分别为 `vm/vm_e2e_harness.py`、`vm/vm_e2e_batch2_fixture.py`。
- 第三批宿主入口为 `vm/vm_e2e_batch3_host.py`，来宾入口为 `vm/vm_e2e_batch3.py`。

## 钻带独立机台专项

新批与续测先看[默认盘库入口](../docs/context/DRL_MACHINE.md#新批次盘库接入)。下列文件包含配套模块。

- 工具包与核验入口包括 `build_drl_machine_kit.py`、`check_drl.py`、`check_drl_hooks.py`、`check_drl_deployment.py`。
- 批次与盘库包括 `drl_batch_entries.py`、`drl_inventory_phase.py`、`drl_job_inventory.py`。
- 机台与部署包括 `drl_machine_check.py`、`drl_machine_install.py`、`drl_deployment_inputs.py`、`drl_prototype.py`。
- Hook 与配刀回放包括 `drl_hooks.py`、`drl_hook_input.py`、`drl_hook_table.py`、`drl_hook_check.py`、`drl_table_replay.py`。
- 隔离试验包括 `drl_lab_capture.py`、`drl_lab_machine.py`、`drl_lab_nc.py`。
- NC 与几何复核包括 `drl_nc_cycle.py`、`drl_nc_trace.py`、`drl_nc_rows.py`、`drl_nc_report.py`、`drl_geometry.py`。
- 单轮与跨站核验包括 `drl_run_check.py`、`drl_station_baseline.py`、`drl_station_suite.py`。
- 第四阶段选样与验收包括 `drl_phase4_samples.py`、`drl_phase4_sources.py`、`drl_phase4_pair.py`、`drl_phase4_acceptance.py`。

## 诊断与开发辅助

- 诊断包分诊与开发包离线审查分别用 `triage_diag.py`、`audit_branch_pack.py`。
- 开发侧栏与快捷键用 `dev_dock.cmd`、`bind_dev_hotkey.py`。旧版 Genesis 入口适配见 `genesis_runner_compat.py`。
- Genesis 知识库构建与解析使用 `build_genesis_kb.mjs`、`genesis_kb_parsers.mjs`。
