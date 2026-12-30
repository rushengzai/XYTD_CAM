"""Genesis editor."""

from __future__ import annotations

import os
from contextlib import contextmanager, nullcontext
from typing import TYPE_CHECKING, Any, Callable, Dict, Iterable, Iterator, List, Optional, Sequence, Tuple, Union
from xytd_cam.contracts import LayerMeta

from .genesis_transport import GenesisCommunicationError, logger, _NO_ACTIVE_EDITOR

if TYPE_CHECKING:
    from .genesis_transport import Info

_UNITS_CACHE_KEY = ("get_units",)
_READONLY_PROTO_KINDS = frozenset({"VOF", "VON", "DO_INFO"})
_READONLY_COM_COMMANDS = frozenset({
    "info",
    "get_units",
    "get_work_layer",
    "get_affect_layer",
    "get_disp_layers",
    "get_select_count",
    "display_get_conf",
    "vof",
    "von",
    "zoom_area",
    "zoom_home",
    "ncd_get_current",
})


def _extract_command_name(text: str) -> str:
    raw = text.strip()
    if not raw:
        return ""
    head = raw.split(",", 1)[0].strip()
    parts = head.split()
    if not parts:
        return ""
    if parts[0].upper() in ("COM", "AUX") and len(parts) > 1:
        return parts[1].split(",", 1)[0].strip().lower()
    return parts[0].lower()


def _is_readonly_command(kind: str, payload: str = "", command: str = "") -> bool:
    proto = kind.strip().upper()
    if proto in _READONLY_PROTO_KINDS:
        return True
    if proto == "COM":
        return _extract_command_name(command or payload) in _READONLY_COM_COMMANDS
    return False


class _GenesisEditor:
    if TYPE_CHECKING:
        _editor_restore_pending: bool | None
        _restore_guard: Callable[[], None] | None

        @property
        def communication_failed(self) -> bool: ...
        def get_units(self, *, fresh: bool = False) -> str: ...
        def com(self, command: str, **params: object) -> tuple[str, str]: ...
        def aux(self, command: str, **params: object) -> tuple[str, str]: ...
        def checked_com(self, command: str, **params: object) -> str: ...
        def vof(self) -> None: ...
        def von(self) -> None: ...
        def get_active_context(self, *, live: bool = False) -> tuple[str, str]: ...
        def do_info(self, args: str, units: str | None = "mm") -> Info: ...

    _base_tx_methods: Tuple[Any, ...] = ()
    _runner_job = None

    def _tx_cache_store(self) -> Dict[Any, Any]:
        cache = getattr(self, "_tx_cache", None)
        if cache is None:
            cache = {}
            self._tx_cache = cache
        return cache

    def invalidate_cache(self) -> None:
        """立即清空当前事务内的只读元数据缓存。"""
        cache = getattr(self, "_tx_cache", None)
        if cache:
            cache.clear()

    def _drop_tx_cache_key(self, key: Any) -> None:
        cache = getattr(self, "_tx_cache", None)
        if cache:
            cache.pop(key, None)

    def _read_units(self, *, fresh: bool = False) -> str:
        if fresh:
            self._drop_tx_cache_key(_UNITS_CACHE_KEY)
        return self.get_units()

    def _can_use_tx_cache(self, *, require_info: bool = False) -> bool:
        base = self._base_tx_methods
        if len(base) != 5:
            return False
        base_com, base_command, base_exchange, base_do_info, base_do_info_text = base
        cls = type(self)
        inst = self.__dict__
        if (
            "com" in inst or getattr(cls, "com", None) is not base_com
            or "_command" in inst or getattr(cls, "_command", None) is not base_command
            or "_exchange" in inst or getattr(cls, "_exchange", None) is not base_exchange
        ):
            return False
        if require_info and (
            "do_info" in inst or getattr(cls, "do_info", None) is not base_do_info
            or "do_info_text" in inst or getattr(cls, "do_info_text", None) is not base_do_info_text
        ):
            return False
        return True

    def _cached_tx_call(self, key: Any, loader: Callable[[], Any], *,
                        require_info: bool = False,
                        should_cache: Optional[Callable[[Any], bool]] = None,
                        fresh: bool = False) -> Any:
        if getattr(self, "communication_failed", False):
            self.invalidate_cache()
            return loader()
        if not self._can_use_tx_cache(require_info=require_info):
            return loader()
        cache = self._tx_cache_store()
        if not fresh and key in cache:
            return cache[key]
        value = loader()
        if should_cache is None or should_cache(value):
            cache[key] = value
        else:
            cache.pop(key, None)
        return value
    def _query_editor_value(self, command: str) -> str:
        try:
            status, answer = self.com(command)
            if status == "0":
                return answer
            logger.warning("读取编辑器图层状态失败，%s 状态码 %s：%s", command, status, answer)
        except (RuntimeError, OSError) as exc:
            logger.warning("读取编辑器图层状态失败，%s：%s", command, exc)
        return ""

    def get_editor_layer_state(self, *, strict: bool = False) -> Tuple[str, Tuple[str, ...]]:
        """读取当前工作层和按编辑器顺序排列的影响层。"""
        query = self.checked_com if strict else self._query_editor_value
        work_layer = query("get_work_layer").strip()
        affected_layers = tuple(dict.fromkeys(query("get_affect_layer").split()))
        return work_layer, affected_layers

    def get_displayed_layers(self, *, strict: bool = False) -> Tuple[str, ...]:
        """读取当前已显示的图层列表。"""
        query = self.checked_com if strict else self._query_editor_value
        return tuple(dict.fromkeys(query("get_disp_layers").split()))

    def _cleanup_editor_layers(self, action: str, commands: Iterable[Tuple[str, Dict[str, object]]],
                               errors: Optional[List[str]], *, guard_each: bool = False) -> None:
        if self._editor_restore_pending is False:
            return
        pending = tuple(commands)
        if not pending:
            return
        if self._restore_guard is not None:
            try:
                self._restore_guard()
            except (OSError, RuntimeError, ValueError) as exc:
                self._editor_restore_pending = False
                if errors is not None:
                    errors.append(f"跳过{action}，无法确认原编辑页面：{exc}")
                return
        vof_active = False
        disconnected = False
        try:
            # 还原与清理期间开启 VOF，防止单个非致命错误码在默认 VON 下中止脚本管道。
            try:
                self.vof()
                vof_active = True
            except (RuntimeError, OSError) as exc:
                message = f"{action}（VOF）：{exc}"
                logger.error("%s", message)
                if errors is not None:
                    errors.append(message)
                if self._editor_restore_pending is not None:
                    self._editor_restore_pending = False
                return

            for index, (command, params) in enumerate(pending):
                if index and guard_each and self._restore_guard is not None:
                    try:
                        self._restore_guard()
                    except (OSError, RuntimeError, ValueError, EOFError) as exc:
                        self._editor_restore_pending = False
                        disconnected = self.communication_failed or isinstance(exc, GenesisCommunicationError)
                        if errors is not None:
                            errors.append(f"中止{action}，无法确认原编辑页面：{exc}")
                        break
                try:
                    self.checked_com(command, **params)
                except (RuntimeError, OSError) as exc:
                    message = f"{action}（{command}）：{exc}"
                    logger.error("%s", message)
                    if errors is not None:
                        errors.append(message)
                    if isinstance(exc, GenesisCommunicationError):
                        disconnected = True
                        if self._editor_restore_pending is not None:
                            self._editor_restore_pending = False
                        break
        finally:
            if vof_active and not disconnected:
                try:
                    self.von()
                except (RuntimeError, OSError) as exc:
                    message = f"{action}（VON）：{exc}"
                    logger.error("%s", message)
                    if errors is not None:
                        errors.append(message)
                    if self._editor_restore_pending is not None:
                        self._editor_restore_pending = False

    @contextmanager
    def preserve_editor_state(self, errors: Optional[List[str]] = None, *,
                              guard: Optional[Callable[[], None]] = None,
                              strict_snapshot: bool = False, guard_each: bool = False) -> Iterator[None]:
        """保存显示层、工作层和影响层，退出时尽力还原。严格模式下快照读取失败即中止。"""
        orig_work, orig_affected = self.get_editor_layer_state(strict=strict_snapshot)
        # () 是有效的空现场。只有读失败才不能在退出时清空显示层。
        try:
            orig_displayed = self.get_displayed_layers(strict=True)
        except (RuntimeError, OSError) as exc:
            if strict_snapshot or self.communication_failed:
                raise
            logger.warning("读取编辑器图层状态失败，get_disp_layers：%s", exc)
            orig_displayed = None
        # 内层隔离在收尾时遇到断管，外层还原也跳过余下命令。
        outermost = self._editor_restore_pending is None
        if outermost:
            self._editor_restore_pending = True
            self._restore_guard = guard
        try:
            yield
        finally:
            commands: List[Tuple[str, Dict[str, object]]] = [
                ("affected_layer", {"affected": "no", "mode": "all"}),
            ]
            restore_display = list(orig_displayed or ())
            if orig_work and orig_work not in restore_display:
                restore_display.insert(0, orig_work)
            if orig_displayed is not None:
                commands.append(("clear_layers", {}))
            for index, layer in enumerate(restore_display):
                commands.append(("display_layer", {"name": layer, "display": "yes", "number": (index % 4) + 1}))
            if orig_work:
                commands.append(("work_layer", {"name": orig_work}))
            commands.extend(
                ("affected_layer", {"affected": "yes", "mode": "single", "name": layer})
                for layer in orig_affected
            )
            try:
                self._cleanup_editor_layers("恢复编辑器图层状态", commands, errors, guard_each=guard_each)
            finally:
                if outermost:
                    self._editor_restore_pending = None
                    self._restore_guard = None

    @contextmanager
    def isolated_layer_scope(self, layers: Union[str, Sequence[str]], *, work_layer: Optional[str] = None,
                             clear_selection: bool = True, restore_state: bool = True,
                             errors: Optional[List[str]] = None, strict_snapshot: bool = False,
                             guard: Optional[Callable[[], None]] = None) -> Iterator[None]:
        """将影响层限制为目标图层，并在退出时清理临时状态。"""
        names = (layers,) if isinstance(layers, str) else layers
        targets = tuple(dict.fromkeys(name for name in map(str.strip, names) if name))
        if not targets:
            raise ValueError("isolated_layer_scope 至少需要一个目标图层。")

        def write(command, **params):
            if guard is not None:
                guard()
            self.checked_com(command, **params)

        scope = (self.preserve_editor_state(errors, strict_snapshot=strict_snapshot, guard=guard,
                                            guard_each=guard is not None)
                 if restore_state else nullcontext())
        with scope:
            selection_isolated = False
            try:
                write("affected_layer", affected="no", mode="all")
                if work_layer:
                    write("display_layer", number=1, name=work_layer, display="yes")
                    write("work_layer", name=work_layer)
                for target in targets:
                    write("affected_layer", affected="yes", mode="single", name=target)
                selection_isolated = True
                if clear_selection:
                    write("sel_clear_feat")
                yield
            finally:
                commands: List[Tuple[str, Dict[str, object]]] = []
                if clear_selection and selection_isolated:
                    commands.append(("sel_clear_feat", {}))
                if not restore_state:
                    commands.append(("affected_layer", {"affected": "no", "mode": "all"}))
                self._cleanup_editor_layers("清理临时编辑器图层状态", commands, errors)

    def resolve_context(self, job: Optional[str] = None, step: Optional[str] = None, *,
                        error_message: str = "") -> Tuple[str, str]:
        if any(value is not None and not value.strip() for value in (job, step)):
            raise RuntimeError(error_message or _NO_ACTIVE_EDITOR)
        binding = self._runner_job
        if binding is not None:
            if job:
                binding.require_job(job.strip())
            if step and step.strip().casefold() != binding.step.casefold():
                raise RuntimeError("指定 Step 与本次绑定的目标不一致，请刷新。")
            return binding.context()
        job = (job or os.getenv("JOB") or os.getenv("job") or "").strip()
        step = (step or os.getenv("STEP") or os.getenv("step") or "").strip()
        if not job or not step:
            active_job, active_step = self.get_active_context()
            job, step = job or active_job.strip(), step or active_step.strip()
        if not job or not step:
            raise RuntimeError(error_message or _NO_ACTIVE_EDITOR)
        return job, step

    def open_step(self, job: str, step: str, *, require_group: bool = False) -> None:
        binding = getattr(self, "_runner_job", None)
        if binding is not None:
            from .genesis_session import validate_name

            binding.require_job(job)
            validate_name(step)
            if binding.mode == "readonly_entity":
                raise RuntimeError("只读实体查询禁止打开编辑页。")
            if binding.mode == "strict_existing":
                binding.verify(self, step)
                return
            # netlist_recalc 等命令可能把会话切到虚拟组，先切回已核实的编辑组。
            if binding.grouped and binding.step.casefold() == step.casefold() and binding.group:
                if binding.try_group(self, binding.group):
                    return
            require_group = True
        try:
            answer = self.checked_com("open_entity", name=step, type="step", iconic="no", job=job)
            group = "" if require_group and not isinstance(answer, str) else answer.strip()
            if require_group and not (group.isascii() and group.isdigit()):
                raise RuntimeError("open_entity 未返回有效的编辑组号。")
            if group:
                status, answer = self.aux("set_group", group=group)
                if status != "0":
                    raise RuntimeError(f"Genesis AUX set_group 失败，状态码 {status}：{answer}")
            if binding is not None:
                binding.step = step
                binding.grouped = True
                binding.group = group
                binding.verify(self, step)
        except (OSError, RuntimeError, ValueError, EOFError) as exc:
            if binding is not None:
                binding.lost = True
            if not require_group:
                raise
            error = GenesisCommunicationError if isinstance(exc, GenesisCommunicationError) else RuntimeError
            raise error(f"切页未确认（{job}/{step}）：{exc}") from exc

    def exists(self, entity_type: str, entity: str) -> bool:
        return self.do_info(f"-t {entity_type} -e {entity} -d EXISTS", units="mm").get("gEXISTS") == "yes"

    def resolve_step_context(self, job: str, step: str, *, preferred: str = "", strict=False):
        try:
            steps = self.list_steps(job) or (step,)
        except (OSError, RuntimeError, ValueError):
            if strict:
                raise
            steps = (step,)
        names = {s.casefold(): s for s in steps}
        return names.get(preferred.casefold(), names.get(step.casefold(), step)), steps

    def list_steps(self, job: str, *, fresh: bool = False) -> Tuple[str, ...]:
        def _load() -> Tuple[str, ...]:
            values = self.do_info(f"-t job -e {job} -d STEPS_LIST", units="mm").get("gSTEPS_LIST")
            if isinstance(values, str):
                values = [values]
            return tuple(name.strip() for name in values if name.strip()) if isinstance(values, list) else ()

        return self._cached_tx_call(("list_steps", str(job)), _load, require_info=True, fresh=fresh)

    def list_related_steps(self, job: str, step: str) -> Tuple[str, ...]:
        """按首次出现的顺序遍历目标 Step 及其 S&R 子 Step。"""
        related: Dict[str, str] = {}

        def visit(current: str) -> None:
            key = current.casefold()
            if key in related:
                return
            related[key] = current
            info = self.do_info(f"-t step -e {job}/{current} -d SR", units="mm")
            children = info.get("gSRstep")
            if isinstance(children, str):
                children = [children]
            if isinstance(children, list):
                for child in children:
                    child = child.strip()
                    if child:
                        visit(child)

        visit(step)
        return tuple(related.values())

    def step_dependent_source(self, job: str, step: str) -> str:
        """返回旋转或翻转从属 Step 的直接源 Step。"""
        info = self.do_info(f"-t step -e {job}/{step} -d ATTR", units="mm") or {}
        names, values = info.get("gATTRname"), info.get("gATTRval")
        if isinstance(names, str):
            names = [names]
        if isinstance(values, str):
            values = [values]
        if not isinstance(names, list) or not isinstance(values, list):
            return ""
        attributes = dict(zip(names, values))
        return attributes.get(".rotated_of", "").strip() or attributes.get(".flipped_of", "").strip()

    def resolve_dependent_steps(self, job: str, step: str, *,
                                related_steps: Optional[Sequence[str]] = None) -> Tuple[Tuple[str, str], ...]:
        """按源 Step 在前的顺序解析目标 S&R 树及其上游从属关系。"""
        related = self.list_related_steps(job, step) if related_steps is None else related_steps
        names = {name.casefold(): name for name in related}
        visiting = set()
        visited = set()
        dependent = []

        def visit(current: str) -> None:
            key = current.casefold()
            if key in visiting or key in visited:
                return
            visiting.add(key)
            current = names.get(key, current)
            source = self.step_dependent_source(job, current)
            if source:
                visit(source)
                dependent.append((current, source))
            visiting.remove(key)
            visited.add(key)

        for current in related:
            visit(current)
        return tuple(dependent)

    def sync_dependent_steps(self, job: str, step: str, *,
                             dependent_steps: Optional[Sequence[str]] = None) -> Tuple[str, ...]:
        """按解析顺序更新从属 Step，并返回更新的 Step 名称。"""
        if dependent_steps is None:
            dependent_steps = tuple(dep for dep, _ in self.resolve_dependent_steps(job, step))
        steps = tuple(dependent_steps)
        for dep_step in steps:
            self.checked_com("update_dependent_step", job=job, step=dep_step)
        return steps

    def list_layers(self, job: str, *, strict_types: bool = False,
                    strict_metadata: bool = False, fresh: bool = False,
                    check_optional_metadata: bool = False) -> Tuple[LayerMeta, ...]:
        key = ("list_layers", str(job), bool(strict_types), bool(strict_metadata), bool(check_optional_metadata))

        def _load() -> Tuple[LayerMeta, ...]:
            matrix = self.do_info(f"-t matrix -e {job}/matrix -d ROW -p name+context+layer_type+side", units="mm")
            names = matrix.get("gROWname")
            if not isinstance(names, list):
                raise RuntimeError("Genesis 未返回矩阵图层列表 gROWname。")
            metadata = ("gROWlayer_type", "gROWcontext", "gROWside")
            # 兼容仅返回层名的矩阵。一旦提供属性就核实整组列，避免默认值掩盖截断。
            check_metadata = strict_metadata or (check_optional_metadata and any(col in matrix for col in metadata))
            if strict_types or strict_metadata or check_optional_metadata:
                # 检查归属时保留空值，避免将默认的 misc/document/none 误当成实读属性。
                columns: tuple[str, ...] = ("gROWlayer_type",) if strict_types else ()
                if check_metadata:
                    columns = metadata
                for col in columns:
                    values = matrix.get(col)
                    if (not isinstance(values, list) or len(values) != len(names)
                            or any(not isinstance(value, str) for value in values)):
                        raise RuntimeError(f"矩阵 {col} 缺失或与图层列表不一致，无法确认所选层类型。")
                seen = set()
                for name in names:
                    if not isinstance(name, str):
                        raise RuntimeError("矩阵图层名无效。")
                    name_key = name.strip().casefold()
                    if name_key and name_key in seen:
                        raise RuntimeError(f"矩阵存在同名图层 {name}，无法确认层类型。")
                    seen.add(name_key)

            def field(col: str, index: int, default: str) -> str:
                values = matrix.get(col)
                if check_metadata:
                    if TYPE_CHECKING:
                        assert isinstance(values, list)
                    return values[index].strip().lower()
                if check_optional_metadata:
                    return ""
                if isinstance(values, list) and index < len(values):
                    return values[index].strip().lower() or default
                return default

            return tuple(
                LayerMeta(name.strip(), field("gROWcontext", i, "misc"),
                          field("gROWlayer_type", i, "" if strict_types else "document"), field("gROWside", i, "none"))
                for i, name in enumerate(names) if name.strip()
            )

        return self._cached_tx_call(key, _load, require_info=True, fresh=fresh)
