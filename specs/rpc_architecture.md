# XYTD_CAM 非阻塞 RPC 解耦架构规格（V1.0）

> 适用范围：`XYTD_Dock.exe`（常驻交互层）、`GenesisRpcBridge`（事务桥接层）与 `XYTD_Runner.exe`（瞬态无头执行层）。

---

## 1. 核心架构原则

1. **交互层与 Genesis 脚本锁彻底分离**：
   - `XYTD_Dock.exe`（PE GUI `Subsystem=2`）作为常驻且独立于 Genesis `COM script_run` 管道之外的 PyQt5 进程，以**非模态独立顶层窗体**托管全部 10 个子功能窗口（`parent=None`，不随 Dock 贴边隐藏）。
   - 窗口打开、停留、查看结果、等待导出期间，Genesis 上**无任何脚本进程存活**，Genesis 保持 100% 可自由缩放、选层、删改图元与切换 Step。
2. **瞬态无头执行器**：
   - `XYTD_Runner.exe`（PE Console `Subsystem=3`）**严禁导入 `PyQt5` 或 `xytd_cam.ui.*_window`**（由 `scripts/check_release.py` 静态 AST 门禁 `runner_no_qt` 强制校验）。
   - 每次需要与 Genesis 通信时，由 `GenesisRpcBridge` 通过 `gateway.exe <session> "COM script_run,name=<runner>,params=--rpc <req_posix> <res_posix>"` 拉起瞬态 `XYTD_Runner.exe`，在 `PipeTransport` 下执行**单个原子后端动作**，将结果原子写入 `<res_posix>` 后立即退出进程，释放 Genesis 主线程。
3. **契约单源、业务零重写**：
   - 11 个业务模块后端服务（`src/xytd_cam/modules/*`）与 `src/xytd_cam/ui/contracts.py` 既有 Context/Request/Result/Protocol 保持完全兼容。
   - 前端通过 `RpcServiceProxy` 透明调用 `XxxServiceProtocol`，与离线 `_Preview*Service` 共享同一前端代码路径。

---

## 2. RPC 协议与数据编解码（`core/rpc_codec.py`）

- 仅使用 Python 3.8 标准库 `json` + 显式白名单类型映射（严禁 `pickle`/`eval`）。
- 请求 JSON 信封（UTF-8）：
  ```json
  {
    "version": 1,
    "tool_id": "makedwg",
    "action": "export_dwg",
    "args": [ ... ],
    "kwargs": { ... }
  }
  ```
- 响应 JSON 信封（UTF-8）：
  - 成功：`{"version": 1, "ok": true, "result": <encoded>}`
  - 失败：`{"version": 1, "ok": false, "error_type": "RuntimeError", "message": "..."}`
- 类型包装规则：
  - 基本类型（`None`/`bool`/`int`/`float`/`str`）直出；
  - `tuple` 编码为 `{"__tuple__": [...]}`；
  - 白名单 `dataclass` 编码为 `{"__dc__": "<ClassName>", "fields": {...}}`（反序列化严格校验类名在白名单内，并兼容新增可选默认字段）。

---

## 3. 允许调用的工具与动作白名单

| `tool_id` | 后端 Service | 允许 `action` |
| :--- | :--- | :--- |
| `makedwg` | `MakeDwgService` | `load_context`, `run`, `export_dwg` |
| `fengbian_2l` | `FengbianService(client, mode="2l")` | `load_context`, `run` |
| `fengbian_4l` | `FengbianService(client, mode="4l")` | `load_context`, `run` |
| `output_tgz` | `OutputTgzService` | `load_context`, `run` |
| `output_dxf` | `OutputDxfService` | `load_context`, `run` |
| `output_gerber` | `OutputGerberService` | `load_context`, `run` |
| `output_drl` | `OutputDrlService` | `load_context`, `run` |
| `endhole` | `EndholeService` | `load_context`, `load_tools`, `apply` |
| `align_frame` | `AlignFrameService` | `load_context`, `run` |
| `add_mark_smt` | `AddMarkSmtService` | `load_context`, `run` |
| `stretch_edge` | `StretchEdgeService` | `load_context`, `run` |

---

## 4. 桥接层并发、路径与错误语义（`core/rpc_bridge.py`）

1. **进程内全局串行互斥锁**：`GenesisRpcBridge` 持有 `threading.Lock`，确保同一进程内多窗体同时触发操作时严格串行发送给 Genesis，杜绝并发 `COM script_run` 撞车。
2. **纯 ASCII 临时交换目录**：请求/响应文件路径不得含非 ASCII 字符或空格（规避 Genesis `COM script_run` 参数解析问题）；优先使用纯 ASCII 且无空格的 `%TEMP%/xytd_rpc`，否则回退 `C:/tmp/xytd_rpc`（可通过环境变量 `XYTD_RPC_DIR` 覆盖以便单测隔离）。每次调用在 `finally` 中清理临时请求与响应文件。
3. **分层超时**：
   - 只读查询类（`load_context` / `load_tools`）：默认 `60s`；
   - 执行/导出类（`run` / `export_dwg` / `apply`）：默认 `300s`（大料号导出/网络检测不误杀）。
4. **标准错误分类 `RpcError(RuntimeError)`**：
   - `runner_missing`：未找到 `XYTD_Runner.exe`；
   - `no_session`：未检测到运行中的 Genesis 会话；
   - `timeout`：Genesis 响应超时（提示检查 Genesis 是否有未关闭的内置弹窗）；
   - `gateway_busy`：Gateway 执行失败或返回非零状态且无响应文件（提示先完成/关闭 Genesis 当前交互弹窗后重试）；
   - `remote_error`：后端 Service 抛出的业务异常（如缺少 `gko`、未打开编辑器、目标层不存在等），直接向用户透传清晰中文消息；
   - `protocol_error`：响应文件损坏或版本不匹配。

---

## 5. `XYTD_Runner.exe` 命令行契约

- `--self-check`：校验 11 个后端 Service 与 `rpc_codec` 注册表加载正常，打印 `OK` 后以退出码 `0` 退出（不连接 Genesis、不加载 PyQt5）。
- `--rpc <req_path> <res_path>`：
  - 全程禁止向 `stdout` 输出任何日志或调试信息（`stdout` 专供 `PipeTransport` 与 Genesis 通信）；
  - 通过 `setup_logging()` 将日志写入磁盘日志文件；
  - 执行完毕用原子替换写回 `<res_path>`，成功退出 `0`，内部异常写回 `ok=false` 后退出 `0`（或严重启动异常退出 `1`）。
