# 钻带导出与清孔（Output DRL）

## Sub-features
- 仅展示钻孔属性层、多机台预设切换（含卡片高度稳定校验）
- 非标 Step 命名（`ORIG/EDIT`、`NET/PCS`、旋转/翻转从属 Step）只读来源规划
- 清孔前安全预检（缺依赖、循环引用、临时层冲突、未知图元拦截）
- 导出内容逐孔核验（防漏孔、多孔、错径、槽方向反转或端点偏移 ≥1µm）

## How to get to it (user POV)
1. 在 `XYTD_Dock` 打开「导出钻带」，勾选目标钻孔层并选择机台与涨缩预设。
2. 点击导出，核对无预检异常后检查输出目录钻带文件与核验回执。

## Driving it with harness
- **离线验证**：
  ```powershell
  $env:PYTHONPATH="src"
  .\.venv312\Scripts\python.exe -m unittest tests/test_output_drl.py tests/test_drl_verify_perf.py -v
  .\.venv312\Scripts\python.exe scripts/check_drl.py
  ```
- **实机（Hyper-V）**：用含 `pnl → set → edit`、旋转/翻转从属子板及槽孔的隔离样本，核对每个真实源 Step 仅清孔一次、内容核验通过才落盘正式目录。

## Gotchas
- 清重孔不可撤销，预检失败或活动页切换后必须立即停止写操作，严禁回退清理无关 `edit`；
- 钻带内容核验未通过时，正式目录旧件必须逐字节保持不变。
