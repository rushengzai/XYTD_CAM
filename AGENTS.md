# XYTD_CAM 项目规则

## 工程边界

- 使用中文沟通。面向 Windows 10/11 x64（不再兼容 Win7），使用 64 位 Python 3.12（优先 `.venv312\Scripts\python.exe`，回退 `py -3.12`），依赖见 [requirements.txt](requirements.txt)。
- 禁止修改 `C:\genesis\e105\`。仓库和安装路径只用 ASCII 字符且不含空格。Win32 `ctypes` 调用显式声明 `wintypes.HWND`。
- 修改界面前查阅 [design.md](design.md)，复用现有设计变量、组件和交互。工艺行为查对应 [规格](specs/)，保留接口、协议和已有用户改动。
- 开发或测试钻带独立机台前按问题查阅[机台开发专属](docs/context/DRL_MACHINE.md)。按其中的路径和分级验证流程，先复用已封存证据做离线回放，再集中做必要的隔离实导。制作新批或续测入口统一使用[默认盘库入口](docs/context/DRL_MACHINE.md#新批次盘库接入)，不得沿用未接入的旧签发脚本或修改已封存批次。
- **核心底座（`src/xytd_cam/core/`）冻结原则与分级护栏**：没有真实故障诊断包（`Genesis原生日志.log` + `Genesis通信.log`）作为证据时，禁止以“顺手防呆 / 预防理论并发”为名向 `core/` 新增状态机分支或隐形拦截；每次现场抓到新的 E105 异常，须脱敏截取 10–35 行真实命令序列沉淀至 `tests/fixtures/e105_logs/` 并纳入 `tests/test_e105_log_replay.py` 回放。安全护栏按风险分级：不可逆写入（删层、删重孔、写钻刀、覆写交付件）保持严格核验，纯只读加载与带弹窗确认的工具优先走 `readonly_entity`，不抢跳用户编辑页。

## 架构分层与门禁铁律

- 职责分层为 `contracts/` ← `core/` ← `modules/` ← `ui/`，下列架构与 UI 规则由 [check_release.py](scripts/check_release.py) 强制检查。
- `contracts/` 统一共享 DTO、工具登记和版本。`contracts_dataclass` 要求显式 `@dataclass(frozen=True)`，仅 `ToolSpec` 保留 NamedTuple 解包接口。
- `core/` 只放基础设施。`core_allowlist` 核对 [16 个模块及包入口](scripts/release_guardrails.py)，不得放入业务文件。
- `core_no_tool_hardcode` 禁止底座直接导入具体业务 Context、Request、Result 或写死已注册工具 ID。工具策略在 [tools.py](src/xytd_cam/contracts/tools.py) 登记，专属代理放在 [rpc_proxies.py](src/xytd_cam/modules/rpc_proxies.py)。
- `modules/` 按[六大领域子包](docs/context/MAP.md#源码与入口)与单工具服务组织工艺逻辑。
- `ui/` 承载窗体、视觉、动效和交互，复用已有契约与服务。`ui_structure` 要求根目录仅保留 `__init__.py`、[六个子包](docs/context/MAP.md#源码与入口)及 Python 字节码缓存。子包入口仅写中文文档字符串，不导入模块。
- `layer_boundaries` 禁止前三层导入 UI 或 Qt，契约层和底座也不得导入业务层，含函数内及类型检查分支。
- `no_private_reexports` 在整个包禁止 `from ... import _name as _name`，请直接从定义模块导入。

## 按需读取

1. 接手时确认项目根目录、目标路径适用的规则和已有文档。按任务选择资料，需要定位时用 [项目索引](PROJECT_INDEX.md) 或限定范围搜索。索引和链接仅供选择，不逐项打开。
2. 优先复用仍有效的已知信息。先定位标题、符号、关键词或配置项，再读命中片段及必要上下文。证据不足、冲突或需核对依赖时扩大范围，足够即停。不得为节省上下文跳过规则或割裂上下文。
3. 仅在文件短且全部相关、需理解完整适用规则或任务明确要求整份审查时通读。不要连续分段遍历无关内容或扩展到整库。历史、日志、依赖、产物和数据按需查阅，不读取密钥或无关私人数据。

## 定点维护

1. 只读任务不改记录。任务允许且事实有实质变化时，按索引找到负责该信息的文件。已有等价位置优先沿用。修改前读目标段和必要上下文，局部编辑，不凭片段重写整份文件。
2. 每类事实保留一个权威来源，其他位置用简短摘要和项目内相对链接。版本以 [contracts/tools.py](src/xytd_cam/contracts/tools.py) 为准，由 [ui/theme/tokens.py](src/xytd_cam/ui/theme/tokens.py) 导出，README 保留门禁要求的产物名及工具版本表。冲突先核对来源，缺乏证据时标注“待核实”。
3. 直接修订当前状态，值得追溯的过程归档并更新历史索引。不堆叠互相矛盾的快照，不抄录完整对话或操作流水。标题写明主题，记录核验日期、对象和范围，避免秘密及个人设备私有路径。
4. 分开记录事实、计划、建议、已确认决策和待核实项。分别说明实现、测试、安装、实机验证、用户验收和发布授权。命令列出不代表执行成功，历史结果仅适用于当时范围，操作说明不授予执行权限。
5. 涉及代码、工艺或文档变更时，开发助手在交付前运行 `.venv312\Scripts\python.exe scripts/sync_docs.py`（或 `py -3.12 scripts/sync_docs.py`）。逐项核对受影响入口、规格、风险和验收清单。先看差异，仅对确定性字段按[文档核验](docs/context/RUNBOOK.md#文档核验)执行 `--write` 并再次预览。人工修订行为说明，涉及工艺决策先确认。无需改文档时说明理由。只读询问与审查不执行写入。

## 验证与交付

- 在仓库根目录运行单测（建议设独立偏好路径避免改写本机主题配置）：`$env:PYTHONPATH="src"; $env:XYTD_THEME_PREFS_PATH="$env:TEMP\xytd_test_prefs.json"; .venv312\Scripts\python.exe -m unittest discover -s tests`，日常开发可先跑快速门禁 `.venv312\Scripts\python.exe scripts/check_release.py --fast`（静态 16 项及 `static_analysis` + 核心/改动相关测试，≤ 30s），提交与交付前运行完整发布检查 `.venv312\Scripts\python.exe scripts/check_release.py`（默认包含 `ui_layout` 离屏巡检，纯后端验证可加 `--skip-ui`；提交前另由 `.githooks/pre-commit` 执行 `scripts/lint.py` 源码 800 行软告警 / 1000 行硬上限、测试 1000/1500 行、单函数 90 行软告警 / 180 行硬上限及格式校验，例外见[提交检查](docs/context/RUNBOOK.md#提交检查)）。发版时使用 `--check-dist --build-record <构建记录文件> --strict-git`，并按 [实机清单](specs/release_checklist.md) 与 `scripts/smoke_e2e_board.py` 验证受影响项及跨工具核心流程。
- 文档变更另查本次改动及直接关联的相对路径、标题锚点和迁移内容。改动工具表时按 `tool_id` 逐项对照版本。交付时说明新建、修改、沿用的文件、实际检查结果和未核实项。
