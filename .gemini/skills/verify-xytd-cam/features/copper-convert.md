# 铜皮 / 网格互转与线性分离（Copper & DFM Tools）

## Sub-features
- 线性分离（`linear_separate`）、Surface 分离（`surface_separate`）
- 网格转铜皮（`mesh_to_copper`）、铜皮转网格（`copper_to_mesh`）
- 填充间隙（`fill_gap`）、加泪滴（`teardrop`）及铜皮圆滑（`smooth_copper`）
- 默认全不勾、换料号清空、写前 `copy_layer` 备份与异常中断原图保全

## How to get to it (user POV)
1. 在 `XYTD_Dock`「单片处理」分组打开对应铜皮/DFM 工具，确认默认未勾选任何层。
2. 选层并配置阈值/局部模式，执行后核对原走线/焊盘完好、无残留 `+++` 备份层。

## Driving it with harness
- **离线验证**：
  ```powershell
  $env:PYTHONPATH="src"
  .\.venv312\Scripts\python.exe -m unittest tests/copper_linear_cases.py tests/copper_mesh_cases.py tests/copper_dfm_params_cases.py tests/test_copper_linear_output.py -v
  ```
- **实机（Hyper-V）**：用含密集铺线、负片孔洞、大开窗网格与独立走线的副本，核对局部模式不删未选图元、整板不动走线焊盘、写回失败保留完整备份并停止后续层。

## Gotchas
- `valor_dfm_fill_to_outline` 产物出现异常或单双下划线冲突时，严禁触发原层线弧删除；
- 存在同名层占用时须保留并拦截，禁止删除归属不明层。
