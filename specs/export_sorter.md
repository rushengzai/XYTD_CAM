# 行为规格卡：资料导出自动分拣引擎（ExportSorter）

- **来源依据**：既有产线分拣脚本 `job-sorter.ps1` 与实机录制单体图导出日志（`2s43517a0-s`）
- **适用范围**：统一接入 6 个出图输出模块：`makedwg`、`makedwg_smt`（单片处理），`output_tgz` / `output_dxf` / `output_gerber` / `output_drl`（资料导出）。
- **公共单源模块**：[export_sorter.py](../src/xytd_cam/core/export_sorter.py)（零 GUI 依赖，前后端共享；含 `default_job_export_dir`（默认 `D:/job/<JOB>/<JOB><suffix>/`，支持 `XYTD_JOB_EXPORT_ROOT`）、`sorted_drl_path`、`run_staged_export(..., isolate=True)` 与 `restore_scale_separators`）。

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
   - 2026-12-21 核对，TGZ、普通 [DXF](output_dxf.md) 和 [GBR](output_gerber.md) 无论分拣开关、目标路径为何，都先在本批独立英文目录生成文件。DXF 和 GBR 在该目录内按各自规格补回涨缩标记前缺失的空格。只有预期文件齐全、非空、可读且无多余同扩展名文件，才按分拣开关交付。旧件不参与本次产物判定。关闭分拣时保留核验后的文件名和原目录返回格式。
   - [单体图](makedwg.md)同样逐批隔离，按目标层名优先匹配，未命中时要求唯一候选。图框合成及 DXF 结构校验均在交付前完成。
   - [导出钻带](output_drl.md)单独使用 `genesis_export_tempdir()` 隔离每一批，校验通过后按分拣开关确定正式目录，采用钻带专用的批量交付与恢复流程。
4. **安全搬运原语**：
   - 先计算所有主件及附加副本的最终路径。不同来源映射到同一目标（大小写不敏感）时，改名或移动之前整批停止，例如同批 `gko.dxf` 与 `gko1.dxf` 均映射到 `gko.dxf`。跨批同名重导仍可覆盖，TGZ 禁止覆盖时例外。
   - 在目标目录准备临时副本，比较字节数和 SHA256。全部通过后才迁移无编号旧件、备份待覆盖文件、写回并整批复查。若同组旧无编号件须改回 1 号且本批同时重导 1、2 号，则先备份旧件，交付新 1、2 号。
   - 发生可捕获的文件错误时逆序撤销本次写回并恢复旧件。遇到额外编辑或不能确认恢复时保留现场和对应备份，先人工复核。进程被强制结束或断电时可能已部分写入，普通输出没有钻带专用的中断恢复记录。[模拟目录回归](../tests/test_export_sorter.py)覆盖中文目录、同批冲突、第二目标占用、改名回执丢失及并发修改。共享盘行为待实测。
5. **同料号目录记忆（跨 6 窗体共享）**：
   - 持久化文件：`%APPDATA%\XYTD_CAM\export_dir_state.json`（支持环境变量 `XYTD_EXPORT_STATE_PATH` 测试隔离），结构 `{"job": "<JOB.upper()>", "dir": "<path>"}`。
   - `load_remembered_job_dir(job)`：仅当保存的 `job` 与当前工单一致（不区分大小写）时返回上次选定目录；换新料号或未记录时返回 `""`。
   - `save_remembered_job_dir(job, directory)`：任意导出窗体选定目录后立即落盘。

---

## 2. 文件分拣与改名规则（`auto_sort=True`）

按以下严格优先级执行（`auto_sort=False` 时直接搬入 `selected_dir` 不改名、不建子目录）：

1. **单体图（`kind="dwg"`）**：
   - 剪切至 **`<版本>\DWG`**（保留 `<JOB>-单体图.dxf` 原名），不走普通 DXF 的 `JG` 规则。
2. **贴片图（`kind="smt"`）**：
   - 剪切至 **`<版本>\SMT`**（保留 `<JOB>-贴片图.dxf` 原名），优先于钢网与普通 DXF 的 `JG` 规则。
3. **钢网最高优先级（先于以下 4 类扩展名规则）**：
   - **无料号前缀** 且文件名（不含扩展名，忽略大小写）包含 `gw` 且不含 `gwj`（排除高温胶）→ 剪切至 **`<版本>\SMT\钢网`**。
   - **料号前缀三道判据 `has_part_prefix(base_name, job)`（任一命中即算有料号前缀）**：
     1. 以完整料号开头且后接 `-` / `_` / 空格 / `.` 或结尾（不区分大小写）；
     2. 料号首段（按 `-` / `_` / 空格切分）长度 `>= 4` 且 `base_name` 以该首段开头（不区分大小写）；
     3. 匹配通用料号格式 `^\d[A-Za-z]\d{4,}`。
4. **`.tgz`（`kind="tgz"`）**：
   - 剪切至 **`<版本>\CAM`**。
5. **`.drl`（`kind="drl"`）**：
   - 带非 1:1 涨缩（调用方传入 `drl_is_scaled=True`，或文件名不含扩展名中包含 `+` 或匹配 `(?:^|[_ ])[xy]-[0-9]`（忽略大小写，即 `X-`/`Y-` 前为开头/下划线/空格且后接数字））→ 剪切至 **`<版本>\DRL`**；
   - 1:1 无涨缩 → 剪切至 **`<版本>\DRL\一比一`**。
6. **`.dxf`（`kind="dxf"`）**：
   - 剪切至 **`<版本>\JG`**，并执行 `gko` 单/多块序号改名（兼顾旧 `-jg-` 格式）：
     - 匹配 `(?i)^(?P<pre>.*?gko)(?P<num>\d+)(?P<post>.*)$`，按 `pre.lower()` 分组；
     - 判定多块：`本批同组序号数 > 1` 或 `JG 目录已有同组带数字文件` 或 `JG 目录已有无数字同名文件且本批含非 "1" 序号`；
     - 多块时保留数字，若 `JG` 已有无数字版 `<pre><post>` 且 `<pre>1<post>` 不存在则自动改回 `<pre>1<post>`；
     - 单块时去掉数字写为 `<pre><post>`（`JG` 已有无数字版而本批为 `gko1` 算同一块重导，直接覆盖）；
     - 未命中 `gko` 时兼容旧 `-jg-<num>` / `-jg-` 清理规则。
7. **`.gbr`（`kind="gbr"`）**：
   - **无料号前缀** → 剪切至 **`<版本>\EQ`**（若 `EQ` 目录下恰好只有 1 个子文件夹则放入该子文件夹，0 个或多个则放 `EQ` 根目录），不进生产稿、不进 GERBER。
   - **有料号前缀** → 先剪切至 **`<版本>\飞针资料\生产稿`**，随后按关键词互斥额外复制一份：
     - 命中激光晒网词 `('gto', 'gbo', 'gko-')` → 复制至 **`<版本>\GERBER\激光晒网`**；其中命中 `gko-` 时去掉开头的料号前缀（如 `2S43022-23A0-gko-gbl.gbr` → `gko-gbl.gbr`）；
     - 否则命中 GERBER 词 `('gbl', 'gtl', 'f01', 'fo1', 'ly', 'gbs', 'gts')`（`ly` 按分隔符边界匹配且允许词尾数字：`(^|[-_. ])ly\d*([-_. ]|$)`）→ 复制至 **`<版本>\GERBER`**。
