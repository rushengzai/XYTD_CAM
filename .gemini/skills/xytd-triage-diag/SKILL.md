---
name: xytd-triage-diag
description: XYTD_CAM 故障诊断包（XYTD_故障诊断_*.zip 或故障目录）自动分诊与最小复现技能。收到同事或现场导出的故障诊断包时自动调用，先运行 L2 确定性脚本 `scripts/triage_diag.py` 完成解包脱敏与源码定位，再执行“先红后绿复现单测 → 全门禁回归”闭环。
---

# XYTD_CAM 故障诊断包自动分诊（Benny 模式）

> 目标：先用 L2 确定性脚本一键出指纹、脱敏摘要与候选源码，再以“先红后绿”单测闭环修复根因，避免人工反复口述现场。

## 1. 一键解包、脱敏与定位（L2 机械入口）

在 `D:\XYTD_CAM` 运行：

```powershell
.\.venv312\Scripts\python.exe scripts/triage_diag.py --input <诊断包.zip或目录> --json --out-md <临时分诊单.md>
```

脚本自动完成：
- 防 Zip Slip 安全解包（绝不污染仓库与原包）；
- 提取 `现场快照.json`、`应用日志.log`、`Genesis原生日志.log` 与机台指纹；
- 自动脱敏本机用户名路径等敏感信息；
- 映射 `src/xytd_cam/` 候选源码与 `specs/` 候选规格。

## 2. 生成先红后绿最小复现单测

```powershell
.\.venv312\Scripts\python.exe scripts/triage_diag.py --input <诊断包.zip或目录> --emit-repro tests/test_repro_<简短标识>.py
```

1. 补齐脱敏输入与断言，先运行确认**稳定失败且报错与现场一致（Red）**；
2. 派 Codex 修复根因（遵守 ≤500 行及协议护栏），重跑复现用例转绿（Green）；
3. 严禁把真实客户料号、敏感报文或个人路径带入测试用例。

## 3. 全门禁回归与一页交付

```powershell
$env:PYTHONPATH="src"
.\.venv312\Scripts\python.exe -m unittest discover -s tests
.\.venv312\Scripts\python.exe scripts/check_release.py --skip-tests
```

交付时给出一页结论：**故障指纹**、**根因（精确到文件行号）**、**Red → Green 实测证据**、**Proven / Skipped** 及（仅在涉及工艺口径变更时的）人类决策项。
