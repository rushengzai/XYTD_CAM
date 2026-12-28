# 生成单体图与贴片图（MakeDwg / MakeDwg SMT）

## Sub-features
- 乱序选层沿用矩阵行序、自定义规则分组与正反辅料末尾排列
- `PROFILE` / `GKO` 外形来源切换、A4 横向 1:1 比例排版与预览
- 固定工艺文字与标注尺寸自适应可读性
- 导出后删除本次新建画布层、保留手动微调与异常中断原图保护

## How to get to it (user POV)
1. 在 `XYTD_Dock` 打开「生成单体图」或「生成贴片图」，核对默认识别活动 Step。
2. 选层、调整排版参数并预览，生成画布后点击「导出为 DWG」（覆盖英文直出与中文分拣目录）。
3. 打开生成的 `<JOB>-单体图.dxf` 核对外形完整、1:1 比例与文字不遮挡。

## Driving it with harness
- **离线验证**：
  ```powershell
  $env:PYTHONPATH="src"
  .\.venv312\Scripts\python.exe -m unittest tests/smoke_drawing.py tests/drawing_preview_cases.py tests/drawing_export_cases.py -v
  .\.venv312\Scripts\python.exe scripts/check_ui_layout.py --json
  ```
- **实机（Hyper-V）**：用含缺口/弧边/辅料层的样本核对导出 DXF 实文件（无外形丢失、无空文件、矩阵无残留画布临时层）。

## Gotchas
- 生成画布后若用户切换了外形来源，必须拦截直接导出；
- 导出失败或写回中断时必须保留原有旧件和画布以便核查，禁止静默删原图。
