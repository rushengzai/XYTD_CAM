# 开发、验证与部署手册

[项目索引](../../PROJECT_INDEX.md) · [配置与日志](MAP.md#配置与日志) · [验证缺口](RISKS.md)

以下 PowerShell 命令从仓库根目录运行。按任务选用。本文列的是操作步骤，实际执行范围见 [当前交接](NOW.md)。安装依赖、构建、部署、修改绑定和现场写入均需相应授权。

## 环境与测试

在 Windows 10/11 x64 下使用 64 位 Python 3.12。以下命令优先使用仓库的 `.venv312\Scripts\python.exe`。没有该虚拟环境时，可在确认依赖齐全的环境中改用 `py -3.12`。依赖版本见 [requirements.txt](../../requirements.txt)。仅在已授权且确认目标解释器的环境中使用 `.venv312\Scripts\python.exe -m pip install -r requirements.txt` 还原依赖，避免改动全局环境。线宽线距功能还需核对 [Shapely 加载位置](MAP.md#版本和产物)。

```powershell
$env:PYTHONPATH = "src"
.venv312\Scripts\python.exe -m unittest discover -s tests -v
.venv312\Scripts\python.exe scripts/check_release.py
```

查看用例汇总及退出码。[发布检查](../../scripts/check_release.py) 默认还会分组运行测试，并检查禁用词、版本与工具登记、循环导入、Runner 的 Qt 依赖、打包隐式导入、项目文档链接与锚点、RPC 契约及宿主操作限制。失败时按检查名定位 [对应测试](../../tests/test_check_release.py)。

### 性能回归

2026-12-26 核对。全量测试、默认发布检查、全仓 lint 和构建依次执行，避免相互影响。发布检查在静态检查和普通测试组结束后，依次运行以下两个模块。直接运行 unittest 和发布检查均为两个基准方法分别启动[独立解释器](../../tests/perf_worker.py)。子进程失败、超时或未完成测量均报错。分组规则见[发布分组测试](../../tests/test_release_groups.py)。

- [5 万孔双单位核验](../../tests/test_drl_verify_perf.py)在同一批已解析数据上交替执行两种算法，固定各测六次，双方各有三次先测。每次在计时前执行同样的垃圾回收，计时期间保留正常回收。每次均须完成核验，参考耗时中位数除以当前耗时中位数须至少为 4。
- [高密六层板单层检查](../../tests/test_line_perf_phase2.py)对同一输入独立运行两轮，均从新建检查对象到生成报告。第一轮不追踪内存，耗时须低于 8,000 ms。第二轮用 `tracemalloc` 核对峰值低于 20 MiB。两轮读取状态和报告须一致，保留最小线宽、线距、定位及全精度对照。

## 提交检查

2026-12-21 核验 Windows 开发环境。[代码检查](../../scripts/lint.py)以整个文件为单位，最多 500 个物理行，含注释、空行和末行。旧文件同样适用。代码扩展名见脚本中的 `CODE`，覆盖本项目 Python、MJS、CMD 和 Git 钩子。行尾空白、缺少末尾换行、疑似合并冲突标记以及当前解释器报告的 Python 编译错误均报错。检查不改写文件。

- 仅在 Git 提交时自动运行 lint，错误显示在提交输出中。保存文件时不检查，也不弹窗。
- [提交钩子](../../.githooks/pre-commit)由 Git 的 `sh` 执行。先检查项目解释器，仅在文件不存在时回退 `py -3.12`。无法启动、版本或位数不符时阻止提交，见[解释器选择测试](../../tests/test_pre_commit.py)。
- 钩子只读本次暂存的新增、修改或改名后代码，检查暂存区完整内容。删除文件不检查。违规或读取失败会阻止普通提交。新克隆先确认没有其他自定义钩子，再运行 `git config --local core.hooksPath .githooks`。本地配置由同一仓库的工作树共享，钩子文件取自各工作树当前检出的版本。
- 手动预检用 `.venv312\Scripts\python.exe scripts/lint.py --staged`，全仓盘点用 `.venv312\Scripts\python.exe scripts/lint.py --all`。通过返回 0，违规返回 1。全仓盘点不作为无关提交的前置条件。回归用例见[检查测试](../../tests/test_lint.py)。

## 文档核验

2026-12-21 起，开发助手在交付前按以下流程核对。无需安装 Git 钩子。[同步脚本](../../scripts/sync_docs.py)使用 Python 标准库，不加载 Qt 或运行 CAM 服务。

1. 先运行 `.venv312\Scripts\python.exe scripts/sync_docs.py` 只读预览。[影响分析](../../scripts/doc_impact.py)分别列出暂存、未暂存及未跟踪改动，按工具行、规格链接和共享服务提示复核范围。文档内容按 HEAD 与当前磁盘比较。Git 识别的改名列出两端，否则分别看删除和新增。仅日期时间或空白变化不能证明同步。
2. 比较一段已提交工作用 `.venv312\Scripts\python.exe scripts/sync_docs.py --base 32e71cc`，按需换成本地提交。仅影响分析改为从该提交比到 HEAD，静态检查始终读取当前目录。无 Git 时仍做静态检查，按提示人工核对范围。基线无效先检查提交是否在本地。
3. 对照[版本定义](../../src/xytd_cam/ui/tokens.py)和[工具注册](../../src/xytd_cam/modules/dock.py)核实差异后，运行 `.venv312\Scripts\python.exe scripts/sync_docs.py --write`，再做一次只读预览。只改 README 组件表的版本、产物路径和工具表按 ID 定位的名称、分组、版本。工具增删、重复 ID、表结构不明、链接失效或读写间文件变化时先人工核实，保留原有改动，重新预览。写入用同目录临时文件替换，无差异时不写。
4. 按源码、测试及确认的工艺定点修订说明。检查失败处理、受影响的实机清单和风险。迁移时对照原文核实表格、示例、链接目标和验收范围。仅重构、测试或注释变化可用 `--reason "仅调整测试夹具，入口和工艺不变"` 输出人工说明，交付时保留判断依据。该参数不写记录、不豁免错误。文档改过仍须人工核实语义。脚本不改历史测试数、验收勾选或发布结论。
5. 运行 `git diff --check`、`git status --short`，另查新增文件与已暂存内容。最后执行上节全量测试和默认发布检查。

**默认门禁**　`.venv312\Scripts\python.exe scripts/check_release.py` 和 `--skip-tests` 均只读执行 `version_sync` 和 `readme_links`，无需 Git 差异。前者按 ID 逐项核验登记及两种组件产物名。后者扫描 README、AGENTS、PROJECT_INDEX、design 及 `docs/context/`（含历史）、`specs/` 下的 Markdown，按引用文件所在位置查本地路径和 Markdown 标题锚点。使用常规行内链接和井号标题，重复标题依次加 `-1`、`-2`。不访问外部网址。影响分析和人工复核由开发助手另行执行。

**退出码**　0 表示静态检查通过或指定写入完成，人工待核实项不影响退出码。1 表示检查失败、预览发现待同步字段或写入失败，按文件、行号或 ID 处理。2 表示命令行参数错误。回归用例见[发布检查测试](../../tests/test_check_release.py)与[影响分析测试](../../tests/test_doc_impact.py)。

## 离线预览

在已具备 PyQt5 的环境中选择对应窗口，关闭当前窗口后再运行下一条。预览使用 [模拟服务](../../src/xytd_cam/ui/preview.py)，可检查界面，不能证明 Genesis 操作成功。

```powershell
$env:PYTHONPATH = "src"
.venv312\Scripts\python.exe -m xytd_cam.ui.preview dock
.venv312\Scripts\python.exe -m xytd_cam.ui.preview installer
.venv312\Scripts\python.exe -m xytd_cam.ui.preview recorder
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

只需单个目标时，按需选择 [打包脚本](../../scripts/build_installer.py) 的参数。

```powershell
.venv312\Scripts\python.exe scripts/build_installer.py --target recorder
.venv312\Scripts\python.exe scripts/build_installer.py --target runner
.venv312\Scripts\python.exe scripts/build_installer.py --target dock
```

## 安装与排障

- 图形安装、升级和卸载见 [安装与使用](../../README.md#安装与使用)。静默安装需管理员权限，确认安装目录与仓库、Genesis 目录分开。先把下例中的占位符和路径替换为实际值。
  ```powershell
  & ".\dist\XYTD_CAM_Setup_<APP_VERSION>.exe" --silent --install-dir D:/XYTD_CAM_App --genesis-dir C:/genesis
  ```
- F10 无响应时，核对 [安装位置、绑定和启动脚本](MAP.md#版本和产物)，重启 Genesis 后验证能唤起同一实例。先查相关日志，不手工覆盖绑定。
- 工作台内报错先用[故障诊断中心](../../README.md#故障诊断中心)。维护人员按故障编号查摘要，核对软件版本、操作阶段和执行状态。再按请求编号对照操作记录、应用日志和 Genesis 通信。缺少 Runner 摘要时，按报错时间在[相应日志目录](MAP.md#配置与日志)核对原始堆栈。
- 2026-12-21 起，[安装服务](../../src/xytd_cam/modules/installer.py)根据套件启动脚本识别当前目录，同一 Genesis 不能直接改装到第二目录。旧版已有多份安装时，先卸载非当前目录仅移除对应套件，保留当前 F10 和备份。卸载当前套件时，若原脚本与同名绑定可还原，保留并按提示核对 F10。缺少可还原脚本时清除指向失效启动器的绑定。用户后改的其他绑定不变。见[模拟安装测试](../../tests/test_installer.py)。
- 工单或 Step 识别异常时，核对 [Step 命名和当前日志位置](MAP.md#配置与日志)，按清单的活动上下文场景复测。钻带机台和副钻孔层问题见 [现场限制](RISKS.md#现场限制)。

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

见 [liquid_theme.py](../../src/xytd_cam/ui/liquid_theme.py)。示例中的窗口、按钮、应用样式和保存主题函数由调用方提供。

任意 PyQt5 窗口都可独立复用液体揭示动画，无需接入 CAM 业务。

```python
from xytd_cam.ui.liquid_theme import LiquidRevealConfig, LiquidThemeController

controller = LiquidThemeController(
    host=my_window,
    initial_theme="light",
    config=LiquidRevealConfig(duration_ms=1150),
    apply_theme_fn=lambda mode: apply_my_stylesheet(mode),
    on_theme_change=lambda mode: save_my_theme(mode),
)
theme_btn.clicked.connect(lambda: controller.toggle(origin_widget=theme_btn))
```
