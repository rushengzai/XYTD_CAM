# 行为规格卡：资料输出自动分拣引擎（ExportSorter V1.0）

- **来源依据**：`c:\Users\Administrator\job-sorter\job-sorter.ps1` 与实机录制单体图导出日志（`2s43517a0-s`）
- **适用范围**：统一接入 5 个出图输出模块：`makedwg`（单只处理）、`output_tgz` / `output_dxf` / `output_gerber` / `output_drl`（资料输出）。
- **公共单源模块**：`src/xytd_cam/core/export_sorter.py`（零 GUI 依赖，前后端共享）。

---

## 1. 目录解析、防中文中转与同料号记忆

1. **版本号提取 `extract_version_dir(job: str) -> str`**：
   - 正则 `([A-Za-z])(\d)(?=[-_]|$)` 从料号提取版本号并大写（如 `1S43111A0` → `A0`、`2S37329B0-S` → `B0`），未命中默认 `A0`。
2. **目标版本根目录 `resolve_version_root(selected_dir: Path, job: str) -> Path`**：
   - 用户选到料号文件夹（如 `...\2S43556A0`）→ 返回 `selected_dir / <版本>`（如 `...\2S43556A0\A0`）。
   - **防套娃保护**：若 `selected_dir.name.upper() == <版本>.upper()`（用户已直接选入版本子目录），直接返回 `selected_dir`，避免生成 `A0\A0`。
3. **Genesis 纯英文中转策略 `genesis_staging_dir(target_dir: Path, *, auto_sort: bool)`**：
   - Genesis 2000 导出命令不支持中文路径、空格与逗号。
   - 当 `auto_sort=True` 或 `target_dir` 的 POSIX 路径含非 ASCII 字符、空格或逗号时，创建纯英文无空格临时目录（优先 `%TEMP%` 若为纯 ASCII 且无空格/逗号，否则回退 `C:/tmp`）；Genesis 导出至该临时目录后，由 Python 安全搬运至最终目标目录，并在 `finally` 清理临时目录。
   - 通用流程在 `auto_sort=False` 且 `target_dir` 为纯英文无空格无逗号路径时，保持直出到 `target_dir`。
   - [钻带输出](output_drl.md)单独使用 `genesis_export_tempdir()` 隔离每一批，校验通过后按分拣开关确定正式目录，采用钻带专用的批量交付与恢复流程。
4. **安全搬运原语**：
   - 复制至目标路径（自动建目录、同名覆盖）→ 校验源文件与目标文件字节长度一致 → 剪切模式删除临时源文件。
5. **同料号目录记忆（跨 5 窗体共享）**：
   - 持久化文件：`%APPDATA%\XYTD_CAM\export_dir_state.json`（支持环境变量 `XYTD_EXPORT_STATE_PATH` 测试隔离），结构 `{"job": "<JOB.upper()>", "dir": "<path>"}`。
   - `load_remembered_job_dir(job)`：仅当保存的 `job` 与当前工单一致（不区分大小写）时返回上次选定目录；换新料号或未记录时返回 `""`。
   - `save_remembered_job_dir(job, directory)`：任意导出窗体选定目录后立即落盘。

---

## 2. 文件分拣与改名规则（`auto_sort=True`）

按以下严格优先级执行（`auto_sort=False` 时直接搬入 `selected_dir` 不改名、不建子目录）：

1. **单体图（`kind="dwg"`）**：
   - 剪切至 **`<版本>\DWG`**（保留 `<STEP>-dwg.dxf` 原名），不走普通 DXF 的 `JG` 规则。
2. **钢网最高优先级（先于以下 4 类扩展名规则）**：
   - **无料号前缀** 且文件名（不含扩展名，忽略大小写）包含 `gw` 且不含 `gwj`（排除高温胶）→ 剪切至 **`<版本>\SMT\钢网`**。
   - **料号前缀三道判据 `has_part_prefix(base_name, job)`（任一命中即算有料号前缀）**：
     1. 以完整料号开头且后接 `-` / `_` / 空格 / `.` 或结尾（不区分大小写）；
     2. 料号首段（按 `-` / `_` / 空格切分）长度 `>= 4` 且 `base_name` 以该首段开头（不区分大小写）；
     3. 匹配通用料号格式 `^\d[A-Za-z]\d{4,}`。
3. **`.tgz`（`kind="tgz"`）**：
   - 剪切至 **`<版本>\CAM`**。
4. **`.drl`（`kind="drl"`）**：
   - 带非 1:1 涨缩（调用方传入 `drl_is_scaled=True`，或文件名不含扩展名中包含 `+` 或 `X-` / `Y-` 涨缩标记）→ 剪切至 **`<版本>\DRL`**；
   - 1:1 无涨缩 → 剪切至 **`<版本>\DRL\一比一`**。
5. **`.dxf`（`kind="dxf"`）**：
   - 剪切至 **`<版本>\JG`**，并执行 `gko` 单/多块序号改名（兼顾旧 `-jg-` 格式）：
     - 匹配 `(?i)^(?P<pre>.*?gko)(?P<num>\d+)(?P<post>.*)$`，按 `pre.lower()` 分组；
     - 判定多块：`本批同组序号数 > 1` 或 `JG 目录已有同组带数字文件` 或 `JG 目录已有无数字同名文件且本批含非 "1" 序号`；
     - 多块时保留数字，若 `JG` 已有无数字版 `<pre><post>` 且 `<pre>1<post>` 不存在则自动改回 `<pre>1<post>`；
     - 单块时去掉数字写为 `<pre><post>`（`JG` 已有无数字版而本批为 `gko1` 算同一块重导，直接覆盖）；
     - 未命中 `gko` 时兼容旧 `-jg-<num>` / `-jg-` 清理规则。
6. **`.gbr`（`kind="gbr"`）**：
   - **无料号前缀** → 剪切至 **`<版本>\EQ`**（若 `EQ` 目录下恰好只有 1 个子文件夹则放入该子文件夹，0 个或多个则放 `EQ` 根目录），不进生产稿、不进 GERBER。
   - **有料号前缀** → 先剪切至 **`<版本>\飞针资料\生产稿`**，随后按关键词互斥额外复制一份：
     - 命中激光晒网词 `('gto', 'gbo', 'gko-')` → 复制至 **`<版本>\GERBER\激光晒网`**；其中命中 `gko-` 时去掉开头的料号前缀（如 `2S43022-23A0-gko-gbl.gbr` → `gko-gbl.gbr`）；
     - 否则命中 GERBER 词 `('gbl', 'gtl', 'f01', 'fo1', 'ly', 'gbs', 'gts')`（`ly` 按分隔符边界匹配且允许词尾数字：`(^|[-_. ])ly\d*([-_. ]|$)`）→ 复制至 **`<版本>\GERBER`**。
