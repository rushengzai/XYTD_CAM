"""输出 Excellon 前对单片、拼板及导出 Step 删重孔，任一步失败即中止输出。"""

from __future__ import annotations

import logging
import math
import re
from contextlib import ExitStack
from dataclasses import replace
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

from xytd_cam.core.diagnostic_trace import note_exception, note_machine, note_stage
from .delivery import DrlDeliveryError, deliver_drl_batch, snapshot_drl_targets
from .drl_machine import MACHINE
from .machine_runtime import check_optimization, machine_cycle, pin_measured_receipts
from .selection import (
    PROTOTYPE_MACHINE, board_drill_names, check_drl_dependencies, check_drl_output, drl_output_paths,
)
from .review import ReviewLayer, check_review_destination
from .registration import DrillRegistration, DrillRepeat, _lines
from .verify import _split_feature_body
from xytd_cam.core.export_sorter import (
    default_job_export_dir, genesis_export_tempdir, needs_genesis_staging, resolve_version_root,
)
from xytd_cam.core.genesis_client import ENCODING, ExportService, GenesisClient
from xytd_cam.core.step_naming import ROLE_PNL, is_step_role, load_step_naming_config
from xytd_cam.modules.delete_dup_hole import DeleteDupHoleService, drill_layers, require_drill_page
from xytd_cam.modules.export_format import is_scale_active
from .basics import build_drill_filename, format_drill_scale
from xytd_cam.contracts import (
    DeleteDupHoleRequest, LayerMeta, OutputDrlContext, OutputDrlRequest, OutputDrlResult,
)
from .checks import (
    _check_export_slot, _check_manifest, _DrillEvidence, _validate_drl, _check_layers,
    _read_registration, _drill_matrix, _preflight_layers, _record_failure, _reject_layer,
    _empty, _resolve_drill_steps, _retain_unverified, _sr_children,
)
from .temp import (
    _DISCONNECT, _ExportCleanup, _nc_table, _prepare_flat,
)


logger = logging.getLogger(__name__)
_DEFAULT_MACHINE = "lt_excellon"


def _check_names(job, step, layers):
    if not layers or any(not word or any(c.isspace() or c in ",=/\\;\0" for c in word)
                         for word in (job, step, *layers)):
        raise ValueError("工单、Step 或板层名称无效，请刷新后重新选层。")


def empty_drill_layers(client: GenesisClient, request: OutputDrlRequest) -> tuple[str, ...]:
    """仅读取当前工单。待同步从属层的旧展开不能证明空层。"""
    job, step = request.job.strip(), request.step.strip()
    _check_names(job, step, request.layers)
    errors: list[str] = []
    with client.command_scope(errors):
        entry = require_drill_page(client, job)
        steps = client.list_steps(job)
        if step not in steps:
            raise RuntimeError(f"工单 {job} 缺少 Step {step}，请刷新。")
        matrix = client.list_layers(job, strict_metadata=True, fresh=True)
        if request.layers != board_drill_names(matrix):
            raise RuntimeError("板钻层清单或归属已变化，请刷新后重新选层。")
        _, sync = _resolve_drill_steps(client, job, steps, step, True, [], load_step_naming_config())
        empty = () if sync else tuple(
            name for name in request.layers if name.casefold() != "f01" and _empty(client, job, step, name)
        )
        require_drill_page(client, job, entry)
    if errors:
        raise RuntimeError("查询板层收尾失败，请核对现场后刷新。" + "、".join(errors))
    return empty


def verify_board_selection(client: GenesisClient, request: OutputDrlRequest, matrix: tuple[LayerMeta, ...],
                           *, stale: bool) -> None:
    """只核对快捷操作生成的清单，手选层一律交由完整预检与逐孔核验。"""
    if not request.board_layers and not request.manual_omissions:
        return
    job, step = request.job.strip(), request.step.strip()
    _check_names(job, step, request.board_layers)
    selected, manual = set(request.layers), set(request.manual_omissions)
    if (request.board_layers != board_drill_names(matrix)
            or tuple(row.name for row in matrix if row.name in selected) != request.layers
            or manual & selected
            or tuple(n for n in request.board_layers if n in manual) != request.manual_omissions):
        raise RuntimeError("板钻层清单或归属已变化，请刷新后重新选层。")
    for name in request.board_layers:
        if name in selected or name in manual:
            continue
        if name.casefold() == "f01" or stale or not _empty(client, job, step, name):
            raise RuntimeError(f"无法确认 {step}/{name} 可排除，请刷新后重新选层。未执行删除重孔。")


def _geometry(name: str, features: str) -> dict[str, tuple[str, int]]:
    """源层和临时层可重新编刀。除刀号和图元序号外，保留尺寸、位置、方向、极性和属性。"""
    rows: dict[str, tuple[str, int]] = {}
    try:
        for line in _lines(features, name):
            if not line.strip():
                continue
            body, sep, attrs = line.partition(";")
            parts, _ = _split_feature_body(body)
            kind = parts[0].lstrip("#") if parts else ""
            if kind in ("P", "L"):
                tool = 5 if kind == "P" else 7
                if len(parts) <= tool or not parts[tool].isdecimal() or parts[tool - 1] != "P":
                    return {}
                number = parts.pop(tool)
                parts[0] = kind
                key = " ".join(parts) + sep + attrs
            elif kind == "T":
                number = ""
                key = line
            else:
                return {}
            previous, count = rows.get(key, (number, 0))
            # 跨层允许重编刀。同层同位不同刀可能有不同镀别或公差，不能据此判为重孔。
            if previous != number:
                return {}
            rows[key] = number, count + 1
    except ValueError:
        return {}
    return rows


class DrillCleanupStats:
    def __init__(self):
        self._before: dict[str, dict[str, tuple[str, int]]] = {}

    def capture(self, name: str, features: str) -> None:
        self._before[name] = _geometry(name, features)

    def summary(self, step: str, layers: Sequence[str], records: Sequence[ReviewLayer]) -> str:
        unknown = f"清孔结果　{step} 已执行清孔，实际减少数量未核实"
        found = {row.name: row for row in records if row.stage == "verify" and not row.normalized}
        removed = 0
        positions = set()
        for name in layers:
            before = self._before.pop(name, None)
            if not before or name not in found:
                return unknown
            after = _geometry(name + "_", found[name].features)
            # 同一孔位保留一次才计为消重。新增、整孔消失、属性变化或未清尽均不能据此报数。
            if before.keys() != after.keys() or any(n != 1 for _, n in after.values()):
                return unknown
            for key, (_, count) in before.items():
                if count == 1:
                    continue
                fields = key.split()
                if fields[0] != "P" or not fields[3].startswith("r"):
                    return unknown
                removed += count - 1
                positions.add((name, fields[1], fields[2]))
        if removed:
            return f"清孔结果　{step} 毫米展开少了 {removed} 条重复圆孔记录，涉及 {len(positions)} 个孔位"
        return f"清孔结果　{step} 毫米展开孔位和记录数未变"


def success_message(records: Sequence[ReviewLayer], notes: Sequence[str], summary: str) -> str:
    equivalent = [r.name for r in records if r.normalized or any(f.level == "equivalent" for f in r.findings)]
    title = "钻带导出完成"
    if equivalent:
        title = "【核验通过】" + title + "，已记录等效处理的图层 " + "、".join(equivalent)
    lines = [title, *notes]
    if summary:
        lines.append(summary)
    for row in records:
        lines.extend(f"{row.name}　{f.message}" for f in row.findings if f.level == "equivalent")
    return "\n".join(lines)


def same_name_warning(targets: Sequence[Path]) -> str:
    try:
        if any(path.is_file() for path in targets):
            return "\n输出目录仍有同名钻带，请勿作为本次成品使用。"
    except OSError:
        return "\n未能核对输出目录内的同名钻带，请先核对文件。"
    return ""


def default_job_drill_dir(job: str, export_root: Optional[str] = None) -> str:
    return default_job_export_dir(job, "_DRILL", export_root)


class OutputDrlService(ExportService):
    _format = "钻带"

    def __init__(self, client: GenesisClient, job: Optional[str] = None, step: Optional[str] = None,
                 export_root: Optional[str] = None, *, deployment: Optional[Path] = None):
        super().__init__(client, job, step, export_root)
        self._context: Optional[OutputDrlContext] = None
        # 只由独立站启动端注入，界面输入的机台名和 RPC 请求不能自行启用试验部署。
        self._deployment = deployment

    def load_context(self) -> OutputDrlContext:
        data = self._export_context(default_job_drill_dir, strict_metadata=self._deployment is None)
        self._context = OutputDrlContext(*data, _DEFAULT_MACHINE if self._deployment is None else PROTOTYPE_MACHINE)
        return self._context

    def empty_drill_layers(self, request: OutputDrlRequest) -> tuple[str, ...]:
        if self._deployment is not None:
            raise RuntimeError("专用机台不支持自动排除板钻层。")
        return empty_drill_layers(self._client, request)

    def _check_machine(self, request: OutputDrlRequest) -> Optional[bytes]:
        machine = request.machine.strip()
        if self._deployment is None:
            check_drl_dependencies(machine)
            return None
        baseline = check_drl_dependencies(machine, deployment=self._deployment)
        job = request.job.strip()
        if (not baseline or job not in baseline or job != self._job or request.step != self._step
                or request.step != "pnl"):
            raise RuntimeError("专用机台仅支持已核对的本轮工单及 pnl/f01。")
        if request.layers != ("f01",) and request.layers != tuple(baseline[job].get("trial_layers", ())):
            raise RuntimeError("专用机台仅支持本轮清单已核对的图层组合。")
        ref = baseline[job]["ref"]
        options = ref["options"]
        if (request.x_scale != float(options["xscale"]) or request.y_scale != float(options["yscale"])
                or format_drill_scale(request.x_scale) != options["xscale"]
                or format_drill_scale(request.y_scale) != options["yscale"]
                or ("yes" if request.mirror else "no") != options["mirror"]
                or str(request.angle) != options["angle"]):
            raise RuntimeError("专用机台的涨缩、镜像或旋转与已核对的注册参数不符。")
        return bytes.fromhex(ref["drl_sha256"])

    def _set_units(self, units: str) -> None:
        self._client.checked_com("units", type=units)
        if self._client.checked_com("get_units").strip().lower() != units:
            raise RuntimeError(f"单位回读与 {units} 不一致")

    def _restore_work_layer(self, layer: str) -> None:
        self._client.checked_com("work_layer", name=layer)
        if self._client.checked_com("get_work_layer").strip().casefold() != layer.casefold():
            raise RuntimeError(f"工作层回读与 {layer} 不一致")

    def _remove_temp(self, job: str, temp: str) -> None:
        self._client.checked_com("delete_layer", layer=temp)
        try:
            matrix = self._client.list_layers(job)
        except OSError as exc:
            # info 的本地文件读写失败并不表示 Genesis 管道中断，仍需还原单位。
            raise RuntimeError(f"无法回读矩阵：{exc}") from exc
        if any(row.name.casefold() == temp.casefold() for row in matrix):
            raise RuntimeError(f"删除后矩阵中仍存在 {temp}")

    def _confirm_nc(self, job: str, step: str, temp: str) -> None:
        current = self._client.checked_com("ncd_get_current").casefold().split()
        if current != [part.casefold() for part in (job, step, temp, temp)]:
            raise RuntimeError(f"当前 NC 工单、Step、层或 Set 与 {job}/{step}/{temp} 不符。")

    def _read_repeat(self, job: str, step: str, layer: str,
                     evidence: _DrillEvidence) -> DrillRepeat:
        query = f"-t step -e {job}/{step} -d SR"
        mm, inch = (self._client.do_info(query, units=u) for u in ("mm", "inch"))
        children = _sr_children(mm, step)
        if (len(children) != 1 or _sr_children(inch, step) != children
                or not re.fullmatch(r"[A-Za-z0-9_+-]+", children[0]) or children[0].casefold() == step.casefold()):
            raise ValueError("无法用单个直接子 Step 复核双单位坐标。")
        child = f"-t layer -e {job}/{children[0]}/{layer} -d FEATURES -o break_sr"
        local = f"-t layer -e {job}/{step}/{layer} -d FEATURES"
        return DrillRepeat(mm, inch, *(self._client.do_info_text(q, units=u)
                                      for q in (child, local) for u in ("mm", "inch")),
                           normalized_canned_text=evidence.normalized_canned_text,
                           converted_sources=evidence.converted_sources, converted_pads=evidence.converted_pads)

    def _export_layer(self, job: str, step: str, layer: str, path: Path, request: OutputDrlRequest,
                      original_work: str, cleanup: _ExportCleanup, layer_types: Dict[str, str],
                      notes: List[str], records: list[ReviewLayer], registration=None, panel=False) -> Optional[_DrillEvidence]:
        temp = f"{layer}_"
        # 清重孔、同步从属 Step 与创建之间矩阵可能变化。创建未确认时绝不能按名字补删。
        _check_layers(step, request.layers, _drill_matrix(self._client, request, before_export=True), layer_types,
                      check_text=self._deployment is None)
        write = cleanup.write
        created = False
        creating = False
        try:
            cleanup.work_layer(layer)
            cleanup.confirm()
            creating = True
            self._client.checked_com("create_layer", ins_layer="", layer=temp, context="misc", polarity="positive", type="signal")
            created = True
            write("matrix_layer_type", layer=temp, type="drill", matrix="matrix", job=job)
            write("flatten_layer", target_layer=temp, source_layer=layer)
            cleanup.work_layer(temp)
            note_stage("read_features", current_layer=layer)
            if self._deployment is None:
                evidence, numbered = _prepare_flat(
                    self, job, step, layer, temp, request, cleanup, notes, records, registration, panel,
                )
            write("ncset_cur", ncset="", layer=temp, step=step, job=job)
            write("ncset_cur", ncset=temp, layer=temp, step=step, job=job)
            if self._deployment is None:
                self._confirm_nc(job, step, temp)
            note_stage("ncd_set_machine", current_layer=layer)
            write("ncd_set_machine", thickness=0, machine=request.machine.strip())
            pin_measured_receipts(2)
            write("ncset_units", units="mm")
            note_stage("ncd_auto_all", current_layer=layer)
            write("ncd_auto_all", create_drill="no")
            pin_measured_receipts(4)
            note_stage("ncd_register", current_layer=layer)
            write(
                "ncd_register", xscale=format_drill_scale(request.x_scale), yorigin=0, yoff=0, yscale_o=0,
                xorigin=0, xoff=0, yscale=format_drill_scale(request.y_scale), version=1,
                mirror="yes" if request.mirror else "no", angle=request.angle, xscale_o=0,
            )
            note_stage("ncd_cre_drill", current_layer=layer)
            try:
                write("ncd_cre_drill")
            except RuntimeError as exc:
                if type(exc) is not RuntimeError or "失败，状态码 10004" not in str(exc):
                    raise
                raise RuntimeError(f"{exc}。Genesis 生成钻带失败，常见原因为优化许可 drlopti 不可用、"
                                   "Hook 运行环境缺少 sed 等命令、或 Genesis 存在未关闭弹窗/其他占用；"
                                   "请查看 Genesis 控制台与 logs/gnd.log 中的对应报错。") from exc
            pin_measured_receipts(6)
            _check_export_slot(path)
            if self._deployment is None:
                records.append(ReviewLayer(layer, "export", evidence.features, evidence.inch_features,
                                           evidence.source_tools, font=evidence.font,
                                           normalized=evidence.normalized_canned_text, numbered_tools=numbered))
            note_stage("ncd_ncf_export", current_layer=layer)
            write("ncd_ncf_export", stage=1, name=path.name, dir=path.parent.as_posix(), split=1)
            if self._deployment is None:
                self._confirm_nc(job, step, temp)
                cleanup.confirm()
                table = _nc_table(self._client, path.parent / f"xytd_nc_{request.layers.index(layer)}.txt")
                records[-1].table = table
                self._confirm_nc(job, step, temp)
                return replace(evidence, table=table)
            # 隔离站有固定实录命令序列，沿用同版 LT 整件摘要核对。
            return None
        except _DISCONNECT:
            cleanup.disconnected = True
            if creating and not created:
                cleanup.errors.append(f"临时层 {temp} 创建结果未知，可能残留，未自动删除")
            raise
        finally:
            restore = original_work or layer
            cleanup.attempt(f"显示图层 {restore}", self._client.checked_com,
                            "display_layer", number=1, name=restore, display="yes")
            cleanup.attempt(f"工作层 {restore} 恢复未确认", self._restore_work_layer, restore)
            if created:
                cleanup.attempt(f"临时层 {temp} 可能残留", self._remove_temp, job, temp)

    def _export_layers(self, job: str, step: str, directory: Path, filenames: Tuple[str, ...],
                       request: OutputDrlRequest, errors: List[str], layer_types: Dict[str, str],
                       registration: Optional[DrillRegistration], notes: List[str],
                       records: list[ReviewLayer], *, panel=False) -> Dict[Path, bytes]:
        client = self._client
        digests = {}
        cleanup = _ExportCleanup(client, errors, (job, step) if self._deployment is None else None)
        cleanup.confirm()
        original_units = client.checked_com("get_units").strip().lower()
        if original_units not in ("mm", "inch"):
            raise RuntimeError("无法确认 Genesis 当前单位，已停止导出。")
        original_work = client.checked_com("get_work_layer").strip()
        try:
            if original_units != "inch":
                cleanup.confirm()
                self._set_units("inch")
            for index, layer in enumerate(request.layers):
                path = directory / filenames[index]
                try:
                    # 从属同步可能改变导出 Step 的 Profile。每层展平前确认仍是本批注册边界。
                    if registration is not None and _read_registration(client, job, step, request) != registration:
                        raise RuntimeError("清重孔或同步后 Profile 边界已变化，请刷新工单。")
                    evidence = self._export_layer(
                        job, step, layer, path, request, original_work, cleanup, layer_types, notes, records,
                        registration, panel,
                    )
                except (OSError, RuntimeError, ValueError, EOFError) as exc:
                    reason = _reject_layer(records, layer, path, str(exc))
                    raise RuntimeError(f"图层 {layer}，钻带生成或导出失败，内容未核验，已停止交付：{reason}") from exc
                record = records[-1] if records else None
                if errors:
                    if record is not None:
                        record.reject("临时层或工作层收尾未确认。请先核对现场。")
                        _retain_unverified(path, record)
                    break
                try:
                    _check_manifest(directory, filenames[:index + 1])
                    digests[path] = _validate_drl(
                        path, registration, layer + "_", evidence,
                        lambda: self._read_repeat(job, step, layer, evidence), record=record,
                    )
                except (OSError, RuntimeError, ValueError, EOFError) as exc:
                    reason = _reject_layer(records, layer, path, str(exc))
                    raise RuntimeError(f"图层 {layer}，钻带内容未核验通过，已停止交付：{reason}") from exc
        except _DISCONNECT:
            cleanup.disconnected = True
            raise
        finally:
            if original_units != "inch":
                cleanup.attempt(f"单位 {original_units} 恢复未确认", self._set_units, original_units)
        return digests

    def _dedup_before_output(self, job: str, steps: Sequence[str], layer_types: Dict[str, str],
                             targets: Sequence[str], layers: Tuple[str, ...], notes: List[str],
                             entry: str) -> Tuple[bool, str]:
        """逐 Step 复核钻孔层，保留已处理的对象和首次失败。"""
        def read_matrix(job: str, step: str) -> Sequence[LayerMeta]:
            nonlocal entry, opening
            matrix = self._client.list_layers(job, strict_types=True)
            _check_layers(step, tuple(layer_types), matrix, layer_types, check_text=self._deployment is None)
            if self._deployment is None and opening:
                # 首次读矩阵时仍是来页，打开目标后及下次切页前应停留在该目标。
                require_drill_page(self._client, job, entry)
                entry = step
                opening = False  # 随后的核页由检查表内持有恢复权限的 guard 负责。
            return matrix

        service = DeleteDupHoleService(self._client, metadata=(steps, layer_types), read_matrix=read_matrix,
                                       verify_batch=self._deployment is None)
        started = False
        for step in targets:
            opening = True
            result = service.run(DeleteDupHoleRequest(job=job, step=step, layers=layers))
            started = started or service.checklist_attempted
            if not result.ok:
                return started, f"删除重孔前置失败，已中止钻带输出（{step}/{'、'.join(layers)}）\n{result.message}"
            notes.append(f"{step}：{'、'.join(layers)} 已执行删除重孔")
            logger.info("钻带输出前删除重孔完成：%s %s", step, layers)
        return started, ""

    def run(self, request: OutputDrlRequest, *,
            expected_layer_types: Optional[Dict[str, str]] = None, confirmed_source_step: str = "") -> OutputDrlResult:
        job, step, directory = request.job.strip(), request.step.strip(), request.output_dir.strip()
        if (not job or not step or not directory or not request.machine.strip() or not request.layers
                or any(not layer.strip() for layer in request.layers)):
            return OutputDrlResult(False, message="请提供工单、Step、输出目录、机台和要导出的图层。")
        if not all(math.isfinite(scale) and float(format_drill_scale(scale)) > 0
                   for scale in (request.x_scale, request.y_scale)):
            return OutputDrlResult(False, message="钻带涨缩系数必须为有限正数，保留五位小数后不能为零。")
        if request.angle not in (0, 90, 180, 270):
            return OutputDrlResult(False, message="钻带角度必须为 0、90、180 或 270 度。")
        names = {name.strip().casefold() for name in request.layers}
        if len(names) != len(request.layers):
            return OutputDrlResult(False, message="所选钻孔层不能重复。")
        if any(f"{name}_" in names for name in names):
            return OutputDrlResult(False, message="所选图层与临时钻孔层名冲突。")
        machine = request.machine.strip()
        note_machine(machine)
        note_stage("init", step=step, layers_count=len(request.layers), angle=request.angle, mirror=request.mirror)
        values = (job, step, machine, *request.layers)
        if any(any(char in value for char in ",=\r\n\0") for value in values):
            return OutputDrlResult(False, message="工单、Step、机台或图层名包含无效的 Genesis 命令分隔符。")

        target = Path(directory)
        output_dir = target.as_posix().rstrip("/") + "/"
        client = self._client
        scaled = is_scale_active(request.x_scale, request.y_scale)
        errors: List[str] = []
        failure = ""
        dedup_notes: List[str] = []
        files: Tuple[str, ...] = ()
        sorted_paths: Tuple[str, ...] = ()
        dedup_started = False
        registration = None
        records: list[ReviewLayer] = []
        targets: tuple[Path, ...] = ()
        stats = DrillCleanupStats()
        stack = ExitStack()
        export_dir = None
        try:
            filenames = tuple(build_drill_filename(job, layer, request.x_scale, request.y_scale)
                              for layer in request.layers)
            " ".join(values + filenames).encode(ENCODING)
            exported = tuple(sorted(filenames))
            targets = drl_output_paths(target, job, exported, auto_sort=request.auto_sort, scaled=scaled)
            expected_digest = self._check_machine(request)
            check_review_destination(target, targets)
            check_drl_output(target, job, filenames, auto_sort=request.auto_sort, scaled=scaled)
            originals = snapshot_drl_targets(targets)
            # 无论是否分拣，清重孔之前就要落实本批独占的空目录。
            export_dir = stack.enter_context(genesis_export_tempdir())
            if any(export_dir.iterdir()):
                raise RuntimeError(f"钻带中转目录非空，已停止导出：{export_dir}")
            with machine_cycle(machine, export_dir, filenames), client.command_scope(errors):
                steps = client.list_steps(job)
                if step not in steps:
                    raise RuntimeError(f"工单 {job} 中不存在 Step {step}。")
                if request.board_layers and self._deployment is not None:
                    raise RuntimeError("专用机台不支持自动排除板钻层。")
                matrix = _drill_matrix(client, request)
                if self._context and self._context.job.casefold() == job.casefold():
                    expected_layer_types = {row.name: row.layer_type for row in self._context.layers}
                layer_types = _check_layers(step, request.layers, matrix, expected_layer_types,
                                            check_text=self._deployment is None)
                drilling = set(drill_layers(matrix))
                layers = tuple(name for name in request.layers if name in drilling)
                config = load_step_naming_config()
                clean_steps, sync_steps = _resolve_drill_steps(client, job, steps, step, bool(layers), dedup_notes, config)
                # 已确认原点行为的是直接拼板。待同步从属的旧 Profile 仍须在同步后复读。
                panel = not sync_steps and is_step_role(step, ROLE_PNL, config)
                note_stage("plan", clean_steps=list(clean_steps), sync_steps=list(sync_steps), layer_types=layer_types)
                entry = ""
                if self._deployment is None:
                    entry = require_drill_page(client, job)
                    if confirmed_source_step and entry.casefold() not in (confirmed_source_step.casefold(), step.casefold()):
                        raise RuntimeError(f"未确认当前编辑页，已切换至 {job}/{entry}，请刷新后重新确认。")
                    verify_board_selection(client, request, matrix, stale=bool(sync_steps))
                    try:
                        registration = _read_registration(client, job, step, request)
                        note_stage("registration", profile_bounds=[str(v) for v in registration.profile_bounds])
                    except (OSError, RuntimeError, ValueError, EOFError) as exc:
                        raise RuntimeError(f"钻带内容未核验，无法确认注册边界：{exc}") from exc
                    note_stage("preflight")
                    if machine == MACHINE:
                        check_optimization(client, export_dir)
                    _preflight_layers(client, request, registration, records, stale=bool(sync_steps), panel=panel,
                                      stats=stats)
                    require_drill_page(client, job, entry)
                    if confirmed_source_step:
                        # 首个清孔对象可能是关联单片，必须先验证用户确认的导出页可达。
                        client.open_step(job, step, require_group=True)
                        entry = require_drill_page(client, job, step)
                note_stage("dedup")
                dedup_started, dedup_error = self._dedup_before_output(
                    job, steps, layer_types, clean_steps, layers, dedup_notes, entry,
                )
                if dedup_error:
                    raise RuntimeError(dedup_error)
                note_stage("sync")
                current = clean_steps[-1] if clean_steps else entry
                if sync_steps and self._deployment is None:
                    for dependent in sync_steps:
                        require_drill_page(client, job, current)
                        client.sync_dependent_steps(job, step, dependent_steps=(dependent,))
                else:
                    client.sync_dependent_steps(job, step, dependent_steps=sync_steps)
                if self._deployment is None:
                    require_drill_page(client, job, current)
                    client.open_step(job, step, require_group=True)
                else:
                    client.open_step(job, step)
                note_stage("export_layers")
                digests = self._export_layers(job, step, export_dir, filenames, request, errors, layer_types,
                                              registration, dedup_notes, records, panel=panel)
            # command_scope 退出时才报告 VON 恢复结果。收尾不完整时绝不发布。
            if not errors:
                note_stage("deliver")
                check_review_destination(target, targets)
                _check_manifest(export_dir, filenames)
                batch = tuple((export_dir / path.name, path) for path in targets)
                if expected_digest is not None and any(digests[path] != expected_digest for path, _ in batch):
                    raise RuntimeError("专用机台钻带与本轮 LT 基准摘要不符，未交付。")
                try:
                    deliver_drl_batch(batch, digests=digests, originals=originals)
                except DrlDeliveryError as exc:
                    if not exc.delivered:
                        raise
                    errors.append(str(exc))
                files = exported
                # 保持旧直写分支的末尾斜杠和空 sorted_paths，仅用于兼容返回协议。
                if needs_genesis_staging(target, auto_sort=request.auto_sort):
                    parents = {path.parent for path in targets}
                    base = next(iter(parents)) if len(parents) == 1 else resolve_version_root(target, job).absolute()
                    output_dir = base.as_posix()
                    sorted_paths = tuple(path.as_posix() for path in targets)
        except (OSError, RuntimeError, ValueError, EOFError) as exc:
            note_exception(exc)
            logger.debug("钻带导出异常", exc_info=True)
            failure = f"钻带导出失败（机台 {machine}）：{exc}"
            if "ncd_set_machine" in failure and "402003" in failure:
                failure += "\n设置机台时报告缺文件，请核对机台定义、Hook 和运行依赖，具体缺件尚未确定。"
        finally:
            self._cleanup(errors, f"释放中转目录 {export_dir}", stack.close)
        if errors:
            cleanup = "收尾失败：" + "；".join(errors)
            failure = f"{failure}\n{cleanup}" if failure else f"钻带导出失败（机台 {machine}），{cleanup}"
        if failure:
            if dedup_started:
                failure += "\n删除重孔可能已修改工单，未回滚，请先核对现场，不要重复执行。"
            if dedup_notes:
                failure += "\n" + "\n".join(dedup_notes)
            if files:
                failure += f"\n整批钻带已交付至 {output_dir}，请核对后再操作：" + "、".join(files)
            else:
                failure += same_name_warning(targets)
            if not files and registration is not None and records and (
                len(records) < len(request.layers) or records[-1].stage != "verify"
                or any(issue.level != "equivalent" for issue in records[-1].findings)
            ):
                failure = _record_failure(request, registration, records, failure, dedup_started, errors, panel)
            logger.error("%s/%s %s", job, step, failure)
            return OutputDrlResult(False, output_dir, files, failure, sorted_paths)
        message = success_message(records, dedup_notes, stats.summary(step, layers, records) if dedup_started else "")
        return OutputDrlResult(True, output_dir, files, message, sorted_paths)
