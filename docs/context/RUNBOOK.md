# 开发、验证与部署手册

[项目索引](../../PROJECT_INDEX.md) · [配置与日志](MAP.md#配置与日志) · [验证缺口](RISKS.md)

以下 PowerShell 命令从仓库根目录运行。按任务选用。本文列的是操作步骤，实际执行范围见 [当前交接](NOW.md)。安装依赖、构建、部署、修改绑定和现场写入均需相应授权。

## 环境与测试

在 Windows 10/11 x64 下使用 64 位 Python 3.12。以下命令优先使用仓库的 `.venv312\Scripts\python.exe`。没有该虚拟环境时，可在确认依赖齐全的环境中改用 `py -3.12`。依赖版本见 [requirements.txt](../../requirements.txt)。仅在已授权且确认目标解释器的环境中使用 `.venv312\Scripts\python.exe -m pip install -r requirements.txt` 还原依赖，避免改动全局环境。线宽线距功能还需核对 [Shapely 加载位置](MAP.md#版本和产物)。

在独立的 PowerShell 会话中运行以下命令，结束后关闭该会话。直接运行单个测试也使用独立的 `XYTD_THEME_PREFS_PATH`，防止读到工作台的主题、位置或 Step 配置。多屏拖拽产生的延迟保存可能到关闭窗口时才执行，测试夹具须在窗口关闭和事件处理完成后才恢复路径。

```powershell
$env:PYTHONPATH = "src"
$env:XYTD_THEME_PREFS_PATH = Join-Path $PWD "build/test-$([guid]::NewGuid())/dock_prefs.json"
.venv312\Scripts\python.exe -m unittest discover -s tests -v
.venv312\Scripts\python.exe scripts/check_release.py
```

查看用例汇总及退出码。[发布检查](../../scripts/check_release.py)为各检查子进程分配独立临时偏好路径。默认执行 **19 项**检查，包括 17 项静态检查（禁用词、版本与工具登记、循环导入、Runner 的 Qt 依赖、打包隐式导入、项目文档链接与锚点、RPC 契约、宿主操作限制、[五项架构门禁](../../AGENTS.md#架构分层与门禁铁律)、[UI 目录结构、内联样式与硬编码色值](../../scripts/release_ui_guardrails.py)和 `static_analysis`）、分组单元测试（`unit_tests`）和离屏 UI 布局与 Token 巡检（`ui_layout`）。加 `--check-dist --build-record <文件> --strict-git` 时共 **21 项**。日常开发可先跑 `--fast`（17 项静态检查 + 核心与改动相关单测，目标 ≤ 30s，不可与 `--skip-tests` / `--check-dist` 同用）。纯后端验证可传 `--skip-ui` 仅跳过 `ui_layout`，`--skip-tests` 同时跳过 `unit_tests` 与 `ui_layout`。失败时按检查名定位[对应测试](../../tests/test_check_release.py)。

### 静态分析

2026-12-30 核对开发工具配置。Ruff 和 mypy 单独登记在 [pyproject.toml](../../pyproject.toml) 的 `dev` 依赖组，与运行时依赖隔离。仅在缺少工具且已获安装授权时执行第一条命令。

```powershell
uv pip install --python .venv312\Scripts\python.exe ruff mypy
.venv312\Scripts\python.exe -m ruff check src scripts
.venv312\Scripts\python.exe -m mypy src/xytd_cam/contracts src/xytd_cam/core
```

根目录存在 `pyproject.toml` 时启用 `static_analysis`。快速模式只跑 Ruff，默认模式还用 mypy 检查契约和底座，包括未标注函数体。缺少所需工具时检查失败。离线无工具机可用 `--skip-static` 应急跳过这一项，其余门禁照常执行，恢复环境后补跑。

2026-12-28 核对 Runner 依赖。收到 `runner_no_qt` 报错时，沿[导入检查](../../scripts/release_imports.py)给出的最短路径和行号排查。扫描从 Runner、RPC 和注册服务开始，包含函数内导入，排除可确定的类型检查和被导入模块的独立预览分支。若报 `hiddenimports_sync`，单独核对[套件清单](../../scripts/build_installer.py)的 `runner_ui` 与允许的共享模块、源码及重复项。检查 `a_runner` 按包名直接展开 `runner_ui`、`contracts`、`modules` 和 `core`，各一次。不要在清单外拼入 Qt 或窗口。调整服务登记方式时，用[独立解释器自检](../../tests/test_runner_geometry.py)比对静态扫描起点与实际加载的服务。仅运行静态检查不能覆盖任意动态导入。

钻带独立机台的测试路径、离线回放、整批实导与停批处理见[机台开发专属](DRL_MACHINE.md)。

### 性能回归

2026-12-29 核对。全量测试、默认发布检查、全仓 lint 和构建依次执行，避免相互影响。发布检查在静态检查和普通并发测试组结束后，进入串行阶段依次运行 3 个模块：两项独立子进程性能基准（`test_drl_verify_perf`、`test_line_perf_phase2`）以及日志并发敏感测试 `test_logging_utils`。直接运行 unittest 和发布检查均为两个基准方法分别启动[独立解释器](../../tests/perf_worker.py)。子进程失败、超时或未完成测量均报错。分组规则见[发布分组测试](../../tests/test_release_groups.py)。

- [5 万孔双单位核验](../../tests/test_drl_verify_perf.py)在同一批已解析数据上交替执行两种算法，固定各测六次，双方各有三次先测。每次在计时前执行同样的垃圾回收，计时期间保留正常回收。每次均须完成核验，参考耗时中位数除以当前耗时中位数须至少为 4。
- [高密六层板单层检查](../../tests/test_line_perf_phase2.py)对同一输入独立运行两轮，均从新建检查对象到生成报告。第一轮不追踪内存，耗时须低于 8,000 ms。第二轮用 `tracemalloc` 核对峰值低于 20 MiB。两轮读取状态和报告须一致，保留最小线宽、线距、定位及全精度对照。

## 提交检查

2026-12-29 核验 Windows 开发环境。[代码检查](../../scripts/lint.py)以整个文件为单位，采用 源码 **800 行软告警 / 1000 行硬上限**（`W800` / `L1000`），`tests/` 文件 **1000 / 1500 行**（`W1000` / `L1500`），均按物理行计（含注释、空行和末行）。Python 单函数 **90 行软告警 / 180 行硬上限**（`W901` / `L180`），测试函数仅告警，`_STYLE_FUNC_EXEMPT` 所列的 `action_styles` 和 `input_styles` 豁免函数行限。旧文件同样适用。代码扩展名见脚本中的 `CODE`，覆盖本项目 Python、MJS、CMD 和 Git 钩子。超过硬上限、行尾空白、缺少末尾换行、疑似合并冲突标记以及当前解释器报告的 Python 编译错误均报错。检查不改写文件。

- 仅在 Git 提交时自动运行 lint，错误显示在提交输出中。保存文件时不检查，也不弹窗。
- [提交钩子](../../.githooks/pre-commit)由 Git 的 `sh` 执行：先检查仓库根是否存在 `.agent_no_commit` 锁文件及是否启用 `XYTD_PROTECT_MAIN=1`（命中即阻断直提 `main`），再检查项目解释器，仅在文件不存在时回退 `py -3.12`。无法启动、版本或位数不符时阻止提交，见[解释器选择测试](../../tests/test_pre_commit.py)。
- 钩子只读本次暂存的新增、修改或改名后代码，检查暂存区完整内容。删除文件不检查。通过 `scripts/lint.py --staged` 后，若所选解释器已安装 Ruff，继续对 `src/` 和 `scripts/` 下暂存的 `.py` 内容运行 `ruff check`。未安装 Ruff 时跳过这一步。违规或读取失败会阻止普通提交。新克隆先确认没有其他自定义钩子，再运行 `git config --local core.hooksPath .githooks`。本地配置由同一仓库的工作树共享，钩子文件取自各工作树当前检出的版本。
- 手动预检用 `.venv312\Scripts\python.exe scripts/lint.py --staged`，全仓盘点用 `.venv312\Scripts\python.exe scripts/lint.py --all`。通过返回 0，违规返回 1。全仓盘点不作为无关提交的前置条件。回归用例见[检查测试](../../tests/test_lint.py)。

## 文档核验

2026-12-21 起，开发助手在交付前按以下流程核对。无需安装 Git 钩子。[同步脚本](../../scripts/sync_docs.py)使用 Python 标准库，不加载 Qt 或运行 CAM 服务。

1. 先运行 `.venv312\Scripts\python.exe scripts/sync_docs.py` 只读预览。[影响分析](../../scripts/doc_impact.py)分别列出暂存、未暂存及未跟踪改动，按工具行、规格链接和共享服务提示复核范围。文档内容按 HEAD 与当前磁盘比较。Git 识别的改名列出两端，否则分别看删除和新增。仅日期时间或空白变化不能证明同步。
2. 比较一段已提交工作用 `.venv312\Scripts\python.exe scripts/sync_docs.py --base 32e71cc`，按需换成本地提交。仅影响分析改为从该提交比到 HEAD，静态检查始终读取当前目录。无 Git 时仍做静态检查，按提示人工核对范围。基线无效先检查提交是否在本地。
3. 对照[版本与工具注册](../../src/xytd_cam/contracts/tools.py)和[工作台分组](../../src/xytd_cam/modules/dock.py)核实差异后，运行 `.venv312\Scripts\python.exe scripts/sync_docs.py --write`，再做一次只读预览。只改 README 组件表的版本、产物路径和工具表按 ID 定位的名称、分组、版本。工具增删、重复 ID、表结构不明、链接失效或读写间文件变化时先人工核实，保留原有改动，重新预览。写入用同目录临时文件替换，无差异时不写。
4. 按源码、测试及确认的工艺定点修订说明。检查失败处理、受影响的实机清单和风险。迁移时对照原文核实表格、示例、链接目标和验收范围。仅重构、测试或注释变化可用 `--reason "仅调整测试夹具，入口和工艺不变"` 输出人工说明，交付时保留判断依据。该参数不写记录、不豁免错误。文档改过仍须人工核实语义。脚本不改历史测试数、验收勾选或发布结论。
5. 运行 `git diff --check`、`git status --short`，另查新增文件与已暂存内容。最后执行上节全量测试和默认发布检查。

**默认门禁**　`.venv312\Scripts\python.exe scripts/check_release.py`（以及 `--skip-tests` / `--skip-ui`）均只读执行 `version_sync` 和 `readme_links` 等 17 项静态检查，无需 Git 差异。前者按 ID 逐项核验登记及两种组件产物名。后者扫描 README、AGENTS、PROJECT_INDEX、design 及 `docs/context/`（含历史）、`specs/` 下的 Markdown，按引用文件所在位置查本地路径和 Markdown 标题锚点。使用常规行内链接和井号标题，重复标题依次加 `-1`、`-2`。不访问外部网址。影响分析和人工复核由开发助手另行执行。

**退出码**　0 表示静态检查通过或指定写入完成，人工待核实项不影响退出码。1 表示检查失败、预览发现待同步字段或写入失败，按文件、行号或 ID 处理。2 表示命令行参数错误。回归用例见[发布检查测试](../../tests/test_check_release.py)与[影响分析测试](../../tests/test_doc_impact.py)。

## 工程巡检、离线分诊与 VM 验收 CLI

2026-12-28 起新增 4 个独立只读/规划命令行入口（默认不修改业务源码与工单原件）：

```powershell
# 1. 全窗 UI 布局、对比度矩阵与硬编码 Token 离屏巡检（已接入 check_release.py）
.venv312\Scripts\python.exe scripts/check_ui_layout.py --themes light,dark --viewports 1600x900,960x520 --tools all --strict-tokens

# 2. 故障诊断包只读离线分诊与回归测试骨架生成
.venv312\Scripts\python.exe scripts/triage_diag.py --input <诊断包.zip或解压目录> --out-md build/triage.md --emit-repro tests/test_repro_tmp.py
# 从 Genesis原生日志.log 提取末尾 30 条有效命令，料号统一为 DEMO_BOARD。范围 10..120，各输出须为不同的新文件。
.venv312\Scripts\python.exe scripts/triage_diag.py --input <诊断包.zip或解压目录> --extract-replay build/replay.log --replay-lines 30

# 3. 同事分支开发包离线静态体检（安全红线、行限、契约、与主干差异）
.venv312\Scripts\python.exe scripts/audit_branch_pack.py --source <开发包.zip或目录> --out-md build/branch_audit.md --report-only

# 4. Hyper-V 隔离验收环境预检、只读介质打包与 ISO 9660 构建（底层 scripts/vm/iso_builder.py；--pack-media 与 --build-iso 互斥，须传入 --source）
.venv312\Scripts\python.exe scripts/vm/vm_verify_runner.py --doctor
.venv312\Scripts\python.exe scripts/vm/vm_verify_runner.py --pack-media --source <样本目录> --out build/vm_media
.venv312\Scripts\python.exe scripts/vm/vm_verify_runner.py --build-iso --source <样本目录> --out-iso build/vm_media.iso
```

## 离线预览

在已具备 PyQt5 的环境中选择对应窗口，关闭当前窗口后再运行下一条。预览使用 [模拟服务](../../src/xytd_cam/ui/previews/preview.py)，可检查界面，不能证明 Genesis 操作成功。

2026-12-27 核对[工作台工具定位](../../src/xytd_cam/ui/dock/line_check_placement.py)。工具初开优先沿用加载窗所在屏，按含标题栏的外框避开置顶工作台。两窗放不下时按提示收起工作台，若悬浮球遮住控件可拖开。非线检工具在短屏上可[滚动正文](../../src/xytd_cam/ui/widgets/compact_tool_body.py)，顶栏和底部操作区保留在外。图层列表和正文分别滚动。告警或结果撑高窗体超出底边时，窗口会向上移。验证方法见[短屏回归](../../tests/test_compact_tool_windows.py)与[实机清单](../../specs/release_checklist.md#a-安装与唤起每次重打包必测)。

```powershell
$env:PYTHONPATH = "src"
.venv312\Scripts\python.exe -m xytd_cam.ui.previews.preview dock
.venv312\Scripts\python.exe -m xytd_cam.ui.previews.preview installer
.venv312\Scripts\python.exe -m xytd_cam.ui.previews.preview recorder
```

## 构建与发布检查

2026-12-26 更新。发布检查使用 64 位 Python 3.12。默认检查覆盖源码和测试。用以下命令单独验证源码环境的几何依赖，无需启动 Genesis。

```powershell
$env:PYTHONPATH = "src"
.venv312\Scripts\python.exe -m xytd_cam.app_runner --check-geometry
```

**构建前**　先确认候选提交、版本、构建位置、旧包保护方式与构建授权。使用干净工作树，避免覆盖 `build/` 和 `dist/` 的留存文件。获授权后运行 `.venv312\Scripts\python.exe scripts/build_installer.py --target all`。构建套件前校验[单体图预置规则](../../specs/makedwg.md#图层规则设置)，生成安装包后从内嵌套件 ZIP 回读规则文件，缺失或与仓库文件字节不一致时构建失败。

**保存来源**　全量构建成功后，将控制台的单行「构建记录 {…}」原样保存到新的 UTF-8 文件，也可只保存该行的 JSON 对象。下例使用 `build/candidate.txt`。不要用事后重算的摘要补写记录。构建前后提交不同、任一检查时工作树有改动或无可用 Git 时，`source_commit` 为 `null`，该记录不能用于放行。

**候选核验**　逐条执行，每条退出码必须为 0。只用 `dist/XYTD_CAM_Suite/` 的正式 Runner。若有失败，保留记录和原包，停止安装。

```powershell
.venv312\Scripts\python.exe scripts/check_release.py --check-dist --build-record build/candidate.txt --strict-git
.\dist\XYTD_CAM_Suite\XYTD_Runner.exe --self-check
.\dist\XYTD_CAM_Suite\XYTD_Runner.exe --check-geometry
```

- `--check-dist` 需要 `--build-record`。[构建记录检查](../../scripts/release_evidence.py)核对候选 HEAD、工作树、套件和采集器版本、启用工具，以及 Setup、Dock、Runner、Recorder 的 SHA256。另查 x64 PE、Python 3.12、四个程序入口、非空 PYZ、关键运行库和安装包内套件 ZIP 与输出目录的逐文件一致性。检查失败退出 1，单独传入 `--build-record` 属于参数错误，退出 2。见[产物回归](../../tests/test_check_release_dist.py)。
- 构建正式套件时依次执行两项自检。常规 `--self-check` 检查服务入口和 RPC 编解码。`--check-geometry` 使用线检模块构造两个焊盘，验证 NumPy、Shapely 和 GEOS 的并集面积与空间索引结果。成功各输出一行 `OK`，失败检查标准错误。普通 RPC 保留延迟加载。见[几何自检](../../tests/test_runner_geometry.py)。
- 安装后仍须核实实际入口和执行器。分发前遵循[实机冒烟清单](../../specs/release_checklist.md)，在固定样本副本上验证受影响项与核心流程，分别记录安装、实机结果和发布授权。

只需单个目标时，按需选择 [打包脚本](../../scripts/build_installer.py) 的参数（可选 `all`、`suite`、`dock`、`runner`、`recorder`）。

```powershell
.venv312\Scripts\python.exe scripts/build_installer.py --target suite
.venv312\Scripts\python.exe scripts/build_installer.py --target recorder
.venv312\Scripts\python.exe scripts/build_installer.py --target runner
.venv312\Scripts\python.exe scripts/build_installer.py --target dock
```

## 安装与排障

- 打开[卸载确认](../../src/xytd_cam/ui/apps/installer_window.py)后，安装按钮与安装快捷键暂停响应。只有“确认卸载并还原”能启动卸载，且只对提示出现时的安装目录和 Genesis 目录生效。更改任一目录后需重新发起。点取消或按 Esc 可返回安装界面。
- 安装向导与独立采集器直接启动时会按窗口所在屏幕检查可用高度。短屏下可在[正文区滚动](../../src/xytd_cam/ui/widgets/compact_tool_body.py)，确认、结果与底部操作留在窗内。展开采集目录或提交备注后会滚到相应输入行。切换屏幕或缩放后等布局稳定，再核对提示和已提交操作的结果，避免重复提交。

- 开发版与 V3.37 候选的[安装器](../../src/xytd_cam/modules/installer.py)默认选择可访问的 D 固定盘，否则改用系统盘。冻结 V3.36 仍会把挂载安装镜像的 D 光驱选为默认盘，提交安装前手动选择可写的本地固定盘。升级时核对原安装目录。
- 图形安装、升级和卸载见 [安装与使用](../../README.md#安装与使用)。静默安装需管理员权限，确认安装目录与仓库、Genesis 目录分开。先把下例中的占位符和路径替换为实际值。
  ```powershell
  & ".\dist\XYTD_CAM_Setup_<APP_VERSION>.exe" --silent --install-dir D:/XYTD_CAM_App --genesis-dir C:/genesis
  ```
- F10 无响应时，核对 [安装位置、绑定和启动脚本](MAP.md#版本和产物)，重启 Genesis 后验证能唤起同一实例。先查相关日志，不手工覆盖绑定。
- F10 正常但读取上下文报 10004 时，先核对活动工单、弹窗、请求编号和 Genesis 控制台。若显示 `Executing C Shell Program` 后接 `XYTD_Runner.exe`，只读核查实际版本的 `all/scr_start.csh` 是否支持直接执行 EXE，以及系统 Hook 和依赖是否匹配。该日志可能出现在分派之前，不能单凭日志判定 EXE 被错误解释。保留回执并停止失败流程，向现场维护人员确认支持的启动环境。不要修改 e105、把 EXE 当脚本执行或重发状态不明的操作。见[Runner 通道说明](../../src/xytd_cam/core/gateway_client.py)。
- 自检、进程启动或控制台出现状态 0 均不能证明 Runner 收到了双向通信的完整回执。经授权的隔离验证需分别核实参数、退出码、只读 COM 状态行和答案行，再核对安装版工作台的新请求及对应响应。记录临时配置和还原结果，按[启动环境风险](RISKS.md#待实机验证)区分兼容试验与原装验收。
- 已验证脚本组合的维护方式见[旧版启动入口适配](#旧版启动入口适配)。无相应授权时只做离线分析。
- 2026-12-26，Windows 安装器在私有目录解包。新发布的程序、共享库、安装配置、脚本及改写的绑定继承各自目标父目录的权限。安装事务提交前检查读取权限及程序和运行库的执行权限。UAC 提权时使用关联的受限令牌，未拆分时只能核验当前身份。安装后按[实机清单](../../specs/release_checklist.md)用现场普通用户核验实际路径，不能仅凭安装退出码或文件摘要判定可用。
- 权限检查失败时回退原件及其权限。若提示回退未完成，保留提示中所有目录及 `.old-` 原件，停止重试，按备份清单核对内容、权限和现场占用。遇到错误 5 留存失败回执和父目录权限，不批量放宽权限。见[权限回归测试](../../tests/test_installer_permissions.py)。
- 工作台内报错先用[故障诊断中心](../../README.md#故障诊断中心)。维护人员按故障编号查摘要，核对软件版本、操作阶段和执行状态。再按请求编号对照操作记录、应用日志和 Genesis 通信。缺少 Runner 摘要时，按报错时间在[相应日志目录](MAP.md#配置与日志)核对原始堆栈。
- 2026-12-21 起，[安装服务](../../src/xytd_cam/modules/installer.py)根据套件启动脚本识别当前目录，同一 Genesis 不能直接改装到第二目录。旧版已有多份安装时，先卸载非当前目录仅移除对应套件，保留当前 F10 和备份。卸载当前套件时，若原脚本与同名绑定可还原，保留并按提示核对 F10。缺少可还原脚本时清除指向失效启动器的绑定。用户后改的其他绑定不变。见[模拟安装测试](../../tests/test_installer.py)。
- 2026-12-27，[升级保护](../../tests/test_installer_upgrade.py)按目标目录读取已有 Step 预设。向导打开后配置被另改时应重新核对。F10 或同名脚本若与受管版本及可还原备份不符，先保留用户改动，停止升级。回退时只在能确认本次 F10 改写范围时合并其他快捷键。遇到占用或并发冲突，按提示核对保留的原件和新件，不直接删除暂存目录。
- 工单或 Step 识别异常时，核对 [Step 命名和当前日志位置](MAP.md#配置与日志)。[多工单模式](MAP.md#多工单核对)下核对展开页、工单清单、自动识别或手选的目标、Runner 切组和实时回读。多页同时展开时直接手选，无需关闭其他工单。清单变动时只需重开工具。单工单默认页查询仍可能在关页后返回原配置，看到窗口与查询不符时停写，核对目标后再刷新。连续两次相同的查询不能单独证明前台页正确。钻带机台和副钻孔层问题见 [现场限制](RISKS.md#现场限制)。

- 2026-12-27，线检读取上下文先按[回执区分](RISKS.md#待实机验证)。若 `display_get_conf` 返回 8008，Runner 已回传有效空上下文且提示打开编辑页，先打开目标工单的 Step，核对活动页后点「刷新」。若 8008 且没有最终回执，核对编辑页后按提示点「重试 / 刷新」。若编辑页已打开仍失败，留存控制台及请求编号，核对 `display_get_conf` 是否受支持。10004 按上文排查。重试只用于读取上下文，未确认的业务动作不得重发。

- **加载失败后先核现场**　按[通信规则](MAP.md#调用链)，所有工具的上下文加载与写入请求均只下发一次、禁止自动重发（其中单体图、贴片图、批量拉边和钻孔取整加载阶段涉及潜在符号清理、探测层或检查表操作，失败后更须核查对应现场对象）。10004、超时或异常时优先核对同一请求的正式回执。没有可信回执也可能已执行。手动刷新或重开前，确认 Runner 已结束、无未决请求，核对工单、活动 Step、工作层和选区，按工具检查未用符号清理记录、Profile 临时层归属或检查表状态。情况不明时保留现场，不重发。
- **运行中切换缩放**　先停止发起写入，等在途操作完成并核对回执、临时对象及现场状态。切换期间保持停写。屏幕可用区变小时，普通工具窗会复核外框并在必要时滚动正文。检查输入中的数值与选区是否保留，遇到工作台遮挡时先收球。旧版若出现绘制错位、按钮位置与点击区域不符，停止点击工具，确认空闲后安全退出工作台。待缩放稳定、复核工单与编辑页后重开，先在无写入界面核对显示和点击位置，再恢复作业。

### 旧版启动入口适配

2026-12-26，[维护工具](../../scripts/genesis_runner_compat.py)仅用于已获授权的 Windows 断网试验，独立于安装器。仓库脚本只登记 V3.36。V3.37 使用单独构建的试验工具，组合摘要和实测范围见[当前基线](NOW.md#当前基线)指向的同批报告。只支持已登记摘要的旧版 e105 启动脚本、原始系统 Hook、Dock 和 Runner。禁止跨版本套用。原生支持 EXE 的环境无需适配。工具不操作工单，不启动 Genesis，不修改 e105。它保持 Gateway 直传 Runner，在系统 Hook 的最后一个 exit 之前仅为指定 Runner 的完整路径设置当前 Shell 的别名，使外层同步启动程序并保留双向管道。

1. 参数格式为 `XYTD_GenesisCompat.exe <check|apply|restore> <Genesis根目录> <套件目录>`。使用正式安装配置中的路径和大小写，限本地独立目录。先核对实际 Gateway 版本和授权范围，确认本机没有其他使用者。若设置了 `GENESIS_EDIR`，只接受 `e105` 或指向同一根目录下 e105 的完整路径。未获得写入许可时不得执行 apply 或 restore。
2. `check` 只读，返回 `original` 表示符合已登记的原始组合，`installed` 表示与预期适配内容逐字节一致。摘要或配置不符、路径含空格或特殊字符、共用根目录有其他版本等情况停止，不能直接替换摘要放行。状态不证明实时通信成功。
3. 关闭所有相关程序并确认无未决请求后才可变更。经授权执行 `apply`，工具复用安装锁，保留 `sys/hooks/script_start.csh.xytd-original`，通过独占句柄更新原文件末段。写入失败时尝试恢复原内容。完整保留备份，不要手动编辑。重复应用不会重复插入。
4. 复查 Hook 摘要和权限，正常启动 Genesis，从安装版工作台读取独立副本上下文，核对请求编号、响应、工单和 Step。另启原有非 Runner 脚本做对照。正常退出再启动复核。出现超时或现场不明时停止，先查明进程和回执，不能重发。按[实机清单](../../specs/release_checklist.md)单独记录首算授权和恢复结果。
5. **卸载、迁移或升级前**，在空闲状态下按原路径执行 `restore`，核对原件字节、修改时间和权限。即使套件已卸载，只要安装父目录仍在，也可按原路径恢复。原装安装器不会管理此适配。备份缺失、外部修改或断电造成内容不匹配时拒绝覆盖，保留现场并由授权维护人员核实。备份在还原后保留。

## 开发调试

2026-12-26 离线核验开发快捷键。F11 和 [dev_dock.cmd](../../scripts/dev_dock.cmd) 共用[侧栏入口](../../src/xytd_cam/app_dock.py)。新开开发版时，独立 Runner 通过 `--dev-src <当前仓库的 src> --self-check` 加载源码并检查工具。升级 Python 后，先预览并核对 `sys/scripts/xytd_dev_dock.csh` 中的解释器路径。启动脚本与预览一致时无需重绑。

再次按 F11 只会唤醒已打开的侧栏。运行期间更新源码或依赖后，首次打开工具可能混用新旧模块，出现 `ImportError: cannot import name`。请先处理好未完成的操作，点击「退出工作台」后再按 F11。退出会清空本次会话的临时进度。若重新启动后仍提示加载失败，请在[应用日志](MAP.md#配置与日志)中查找「导入工具窗体失败」，核对模块路径和缺失名称。

启动工作台时，Runner 缺失、自检失败或超时会触发一次[独立构建](../../scripts/build_installer.py)。临时产物通过自检后才替换开发目录中的 EXE 和 `_internal`，保留日志。源码复检通过后打开侧栏。构建或复检失败会停止启动并提示原因，可在仓库根目录运行 `.venv312\Scripts\python.exe scripts/build_installer.py --target runner` 排查。不会自动安装 Python 依赖，也不会重建 F10 正式套件或自定义路径的 Runner。见[启动与重建测试](../../tests/test_dev_runner.py)。

在仓库根目录用 64 位 Python 3.12 运行[绑定脚本](../../scripts/bind_dev_hotkey.py)。即使用其他 3.12 解释器运行脚本，F11 也优先选用仓库内的 `.venv312`。没有项目解释器时，用 `py -3.12` 调用脚本，F11 沿用该环境。预览和绑定都会核实构建、解绑用的控制台解释器和实际启动程序（优先同目录的 `pythonw.exe`）的版本和位数。检查失败或已有同名脚本与预期不符时，脚本会停止并保留原配置。

先预览并核对 Genesis 根目录和 F11，再按需选择绑定或解绑。正式版使用 F10。只有本次实际解绑且无其他开发键引用时才删除匹配的脚本。见[模拟绑定测试](../../tests/test_bind_dev_hotkey.py)。

```powershell
.venv312\Scripts\python.exe scripts/bind_dev_hotkey.py --dry-run
.venv312\Scripts\python.exe scripts/bind_dev_hotkey.py
.venv312\Scripts\python.exe scripts/bind_dev_hotkey.py --unbind
```

## 液体主题接入示例

见 [liquid_theme.py](../../src/xytd_cam/ui/theme/liquid_theme.py)。示例中的窗口、按钮、应用样式和保存主题函数由调用方提供。

任意 PyQt5 窗口都可独立复用液体揭示动画，无需接入 CAM 业务。

```python
from xytd_cam.ui.theme.liquid_theme import LiquidRevealConfig, LiquidThemeController

controller = LiquidThemeController(
    host=my_window,
    initial_theme="light",
    config=LiquidRevealConfig(duration_ms=820),
    apply_theme_fn=lambda mode: apply_my_stylesheet(mode),
    on_theme_change=lambda mode: save_my_theme(mode),
)
theme_btn.clicked.connect(lambda: controller.toggle(origin_widget=theme_btn))
```

注：默认时长与 `tokens.MOTION.expressive`（`820ms`）对齐；完整工作台场景支持传入 `ThemeSpec` 档位 2 换肤规格，并在系统减动效或应用内 `performance_mode` 开启时自动跳过液体动画直达目标态。
