# 槽刀 +2µm（Slot Add One）

## Sub-features
- 浅/深主题与最小窗宽下预览高亮与勾选解耦（点击行主体仅切换预览）
- 无槽孔刀或读取失败的层禁止勾选
- 按本层原刀号精确写表（`+2 µm`），保持成品径、圆刀、未选层及子 Step 不变
- 反向偏差、换算撞刀整批零写表拦截，回执丢失后按钮与快捷键双重锁定

## How to get to it (user POV)
1. 在 `XYTD_Dock` 打开「槽刀 +2µm」，核对仅含槽刀的层可勾选，点击单层查看槽孔明细。
2. 勾选目标层点击执行，核对完成明细与刷新后独立回读钻径。

## Driving it with harness
- **离线验证**：
  ```powershell
  $env:PYTHONPATH="src"
  .\.venv312\Scripts\python.exe -m unittest tests/test_slot_add_one.py -v
  ```
- **实机（Hyper-V）**：用含同径多刀、跳号及 `499.87 → 501.87` / `500.13 → 502.13 µm` 边界样本核对写表与独立刷新回显。

## Gotchas
- 后选层存在刀径冲突或预览失效时必须整批零写表；
- 首层回执丢失后若刷新失败必须保持锁定，防止二次重复加径。
