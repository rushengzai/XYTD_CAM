---
name: xytd-branch-audit
description: XYTD_CAM 同事分支开发包（如 XYTD_CAM_Source_V* 目录或压缩包）自动化合规与风险审计技能。收到同事代码包需要审查合入风险时调用，先运行 L2 确定性脚本 `scripts/audit_branch_pack.py` 生成分级体检表。
---

# XYTD_CAM 同事分支开发包自动审计

> 目标：用 L2 确定性脚本对同事分支包执行隔离体检与三向对比，只把真正需要业务判断的风险项呈现给用户。

## 1. 一键隔离体检（L2 机械入口）

在 `D:\XYTD_CAM` 运行（绝不直接覆盖主仓）：

```powershell
.\.venv312\Scripts\python.exe scripts/audit_branch_pack.py --source <同事包.zip或目录> --json --out-md <临时审计报告.md>
```

脚本自动完成：
- 防 Zip Slip 隔离解包（兼容多包一层顶层目录）并在结束后自动清理临时目录；
- 对照当前主仓产出按模块分组的 `added / modified / deleted` 清单与版本差异；
- 自动扫描新增/修改文件的阻断项与风险项：语法错误、Git 冲突标记、禁用词、触碰 `C:\genesis\e105\`、裸 `except: pass`、超 500 行、行尾空格、硬编码本机路径、`ui/` 硬编码色值、业务改动缺少配套测试。

## 2. 深度语义复核（按分级报告聚焦）

1. 先处理 **🔴 阻断项（blockers）**：直接给出拒绝直接合入的精确文件、行号与修复要求；
2. 复核 **🟡 风险项（warnings）**：对缺测试或超行数的模块，评估最小补测/拆分成本；
3. 对 **🟢 可采纳项（safe_items）**：按需抽查核心算法/协议 diff，确认无破坏现有契约后给出最小 cherry-pick / 合入方案。
