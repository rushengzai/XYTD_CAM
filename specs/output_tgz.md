# 行为规格卡：输出 TGZ（OutputTgz V1.0）

- **对标旧脚本**：`C:\genesis\AutoCAM.LT\OutPutTgz.LT.exe`
- **日志取证**（10 份跨料号历史日志 100% 一致）：
  - `C:\tmp\log-genflex186a1.29100`（`2s43456a0`）
  - `C:\tmp\log-genflex186a1.28984.20261205.1024`（`1s43463a0`）
  - `C:\tmp\log-genflex186a1.29328.20261204.2026`（`2s43456a0`）
  - `C:\tmp\log-genflex186a1.29328.20261204.1949`（`2s43456a0`）
  - 其余 6 份涵盖 `2s43446a0`、`1s43433a0`、`2s43424a0` 等料号
- **默认输出路径规范**：`D:/job/<JOB.upper()>/<JOB.upper()>_CAM/`（可通过环境变量 `XYTD_JOB_EXPORT_ROOT` 覆盖根目录，默认 `D:/job`）。

---

## 1. 上下文加载（`load_context`）
1. 通过 `client.get_active_context()` 获取当前活动 `(job, step)`（兼容环境变量与 `COM display_get_conf` 兜底）。
2. 计算默认输出目录：`<EXPORT_ROOT>/<JOB.upper()>/<JOB.upper()>_CAM/`（正斜杠、末尾带 `/`）。
3. 返回 `OutputTgzContext(job=job, step=step, default_output_dir=default_dir, archive_filename=f"{job}.tgz")`。

---

## 2. 点击「导出 TGZ」后的执行步骤（`run`）
1. 校验 `request.job` 与 `request.output_dir` 非空；规范化输出目录为正斜杠 POSIX 路径且末尾补 `/`（`normalized_dir = Path(output_dir).as_posix().rstrip("/") + "/"`）。
2. 在本机自动创建输出目录（`Path(output_dir).mkdir(parents=True, exist_ok=True)`）。
3. 若 `request.save_before_export` 为 `True`（默认 `False`，严格对齐原版），先执行 `COM save_job,job=<JOB>,override=no`（若返回非 `"0"` 视为保存失败并中止）。
4. 记录原单位 `COM get_units`，执行 `COM units,type=mm`（与原版日志一致，并在 `finally` 中若原单位为 `inch` 则还原 `COM units,type=inch`）。
5. 执行核心导出指令（参数严格对齐实测日志）：
   ```text
   COM export_job,submode=full,mode=tar_gzip,overwrite=<yes|no>,path=<normalized_dir>,job=<JOB>
   ```
   - `overwrite`：根据 `request.overwrite`（默认 `True`）传 `"yes"` 或 `"no"`。
   - 若返回状态码非 `"0"`，返回 `OutputTgzResult(ok=False, ...)` 并附带状态码与返回信息。
6. 核查输出文件 `<output_dir>/<job>.tgz`（或大小写变体）是否存在并记录大小（字节），返回：
   `OutputTgzResult(ok=True, output_dir=normalized_dir, output_file=<实际路径>, file_size_bytes=<字节数>, message=...)`。
