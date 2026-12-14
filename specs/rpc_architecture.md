# XYTD_CAM Out-of-Process Extension Host & Claim-Check RPC 规格

> 架构边界：`XYTD_Dock.exe`（常驻 UI 宿主）↔ `GenesisRpcBridge`（Claim-Check 串行桥接）↔ `XYTD_Runner.exe`（瞬态无头执行宿主）。
> 工具与动作白名单以代码为唯一真源，见 `src/xytd_cam/app_runner.py::_TOOLS` 与 `src/xytd_cam/core/rpc_bridge.py::_PROXY_TYPES`（由 `XYTD_Runner --self-check` 与 `tests/test_rpc_codec.py` 全量校验，本文不再手写维护）。

## 1. 进程外宿主边界
1. **UI 与 Genesis 脚本锁物理剥离**：`XYTD_Dock.exe`（PE GUI）在 Genesis `COM script_run` 管道之外独立常驻，以非模态顶层窗体（`parent=None`）托管全部业务页面；窗体停留或查看结果期间 Genesis 上零脚本进程存活。
2. **瞬态无头执行宿主**：`XYTD_Runner.exe`（PE Console，由 `check_release.py` 的 `runner_no_qt` 与 `dist_artifacts` 门禁强校验）仅在需要与 Genesis 交互瞬间由 `gateway.exe` 经 `COM script_run` 拉起，在 `PipeTransport` 上完成**单个原子事务**、写回响应后立即退出。
3. **Contract-First DTO Boundary**：前后端仅共享零 GUI 数据契约 `src/xytd_cam/ui/contracts.py`；前端通过 `RpcServiceProxy` 透明调用 `XxxServiceProtocol`，与离线 `--preview` 服务共用同一套视图代码。

## 2. Claim-Check 传输与白名单编解码（`core/rpc_codec.py` / `core/rpc_bridge.py`）
- **寄存凭证交换**：请求写入纯 ASCII 无空格临时目录（优先 `%TEMP%/xytd_rpc`，含中文或空格回退 `C:/tmp/xytd_rpc`，支持 `XYTD_RPC_DIR` 覆盖）的 `req_<pid>_<uuid>.json`，仅通过 `COM script_run,name=<runner>,params=--rpc <req> <res>` 传递路径凭证；执行器经 `.tmp` + `os.replace` 原子落盘 `res_*.json`，调用方在 `finally` 清理临时文件。
- **白名单 JSON 编解码**：仅用 Python 3.8 标准库 `json`（禁 `pickle`/`eval`）；基本类型直出，`tuple` 编为 `{"__tuple__": [...]}`，白名单 `dataclass` 编为 `{"__dc__": "<ClassName>", "fields": {...}}`（严格校验白名单类名并兼容新增默认字段）。
- **进程内串行互斥与分层超时**：`GenesisRpcBridge` 通过进程内 `threading.Lock` 串行化全部调用；查询动作（`load_context` / `load_tools`）默认超时 `60s`，写入/导出动作默认 `300s`。

## 3. 标准错误分类（`RpcError`）
| 错误码 | 语义 |
| :--- | :--- |
| `runner_missing` | 未定位到 `XYTD_Runner.exe` |
| `no_session` | `gateway.exe WHO` 未发现真实 Genesis 会话 |
| `timeout` | 超过动作超时上限（常见于 Genesis 内存在未关闭模态弹窗） |
| `gateway_busy` | Gateway 失败或返回非零且无响应文件 |
| `remote_error` | 远端 Service 抛出的业务异常，透传中文消息 |
| `protocol_error` | 交换目录非法、响应缺失或反序列化失败 |

## 4. `XYTD_Runner.exe` CLI 契约
- `--self-check`：校验 `_TOOLS` 全量 Service 动作与 `rpc_codec` 往返编解码，打印 `OK` 并退出 `0`。
- `--rpc <req_path> <res_path>`：`stdout` 专供 `PipeTransport`（`@%#%@` 协议），禁止任何日志写入 `stdout`；日志统一经 `setup_logging()` 落盘。
