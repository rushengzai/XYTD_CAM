"""输出 Excellon 前对单片、拼板及导出 Step 删重孔，任一步失败即中止输出。"""

from __future__ import annotations

import hashlib
import logging
import math
import re
import stat
from contextlib import ExitStack
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

from xytd_cam.core.drl_delivery import DrlDeliveryError, deliver_drl_batch, snapshot_drl_targets
from xytd_cam.core.drl_parser import parse_drl
from xytd_cam.core.drl_preflight import (
    PROTOTYPE_MACHINE, check_drl_dependencies, check_drl_output, drl_output_paths, read_drill_font,
)
from xytd_cam.core.drl_verify import DrillRegistration, DrillRepeat, verify_drl
from xytd_cam.core.export_sorter import (
    default_job_export_dir, genesis_export_tempdir, needs_genesis_staging, resolve_version_root,
)
from xytd_cam.core.genesis_client import ENCODING, ExportService, GenesisClient, GenesisCommunicationError, Info
from xytd_cam.core.step_naming import (
    ROLE_EDIT, ROLE_ORIG, ROLE_PNL, STEP_ROLES, is_step_role, load_step_naming_config, primary_step_name,
    resolve_step_by_role,
)
from xytd_cam.modules.delete_dup_hole import DeleteDupHoleService, drill_layers
from xytd_cam.modules.output_dxf import build_dxf_scale_suffix, is_scale_active
from xytd_cam.ui.contracts import (
    DeleteDupHoleRequest, LayerMeta, OutputDrlContext, OutputDrlRequest, OutputDrlResult,
)

logger = logging.getLogger(__name__)
_DEFAULT_MACHINE = "lt_excellon"
DRILL_SCALE_DECIMALS = 5
# 兼容旧调用方的默认角色名，实际清孔对象由工单关系决定。
DEDUP_STEPS = ("edit", "pnl")
_DISCONNECT = (GenesisCommunicationError, OSError, EOFError)


def default_job_drill_dir(job: str, export_root: Optional[str] = None) -> str:
    return default_job_export_dir(job, "_DRILL", export_root)


def format_drill_scale(value: float) -> str:
    """保留有效的第五位，其余系数沿用四位 NC 文本。"""
    text = f"{value:.{DRILL_SCALE_DECIMALS}f}"
    return text[:-1] if text.endswith("0") else text


def build_drill_filename(job: str, layer: str, x_scale: float, y_scale: float) -> str:
    # 文件名按注册值生成，避免高精度请求在两处独立舍入。
    suffix = build_dxf_scale_suffix(float(format_drill_scale(x_scale)), float(format_drill_scale(y_scale))) or "_"
    return f"{job.strip().upper()} {layer.strip().upper()}{suffix}.DRL"


def _check_export_slot(path: Path) -> None:
    """只接受本层导出后才出现的文件，避免前一层迟到的文件冒充本层输出。"""
    try:
        path.lstat()
    except FileNotFoundError:
        return
    except OSError as exc:
        # 本地目录检查失败仍需通过原连接恢复工作层和单位。
        raise RuntimeError(f"无法检查中转文件 {path.name}：{exc}") from exc
    raise RuntimeError(f"本层尚未导出，中转目录已有同名文件：{path.name}")


def _check_manifest(directory: Path, expected: Sequence[str]) -> None:
    """每层只能新增自己的成品，日志不参与交付。按目录项核对原始大小写。"""
    actual = set()
    for path in directory.iterdir():
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_nlink > 1:
            raise RuntimeError(f"钻带清单异常，非独立普通文件：{path.name}")
        if path.suffix.lower() != ".log":
            actual.add(path.name)
    missing = set(expected) - actual
    extra = actual.difference(expected)
    issues = []
    if missing:
        issues.append("缺少文件：" + "、".join(sorted(missing)))
    if extra:
        issues.append("多余文件：" + "、".join(sorted(extra)))
    if issues:
        raise RuntimeError("钻带清单不符，" + "；".join(issues))


@dataclass(frozen=True)
class _DrillEvidence:
    job: str
    features: str
    table: str
    inch_features: Optional[str]
    source_tools: str
    font: bytes


def _validate_drl(path: Path, registration: Optional[DrillRegistration], temp: str,
                  evidence: Optional[_DrillEvidence], read_repeat=None) -> bytes:
    # 同一份原始字节用于回读和交付核验，不对换行或坐标做任何转换。
    data = path.read_bytes()
    digest = hashlib.sha256(data)
    try:
        drl = parse_drl(data, path.name)
        if registration is not None:
            if evidence is None:
                raise ValueError("缺少同批钻层核验数据。")
            verify_drl(drl, temp, evidence.features, evidence.table, registration,
                       inch_features=evidence.inch_features, source_tools=evidence.source_tools,
                       job=evidence.job, font=evidence.font, read_repeat=read_repeat)
    except ValueError:
        if evidence is not None:
            logger.error("钻带核验失败 %s 注册=%s DRL SHA256=%s NC刀表=%s",
                         path.name, registration, digest.hexdigest(), evidence.table)
        raise
    return digest.digest()


def _check_layers(step: str, layers: Sequence[str], matrix: Sequence[LayerMeta],
                  expected: Optional[Dict[str, str]] = None) -> Dict[str, str]:
    available = {row.name: row.layer_type for row in matrix}
    missing = [name for name in layers if name not in available]
    if missing:
        raise RuntimeError(f"Step {step} 缺少图层：{', '.join(missing)}")
    for name in layers:
        if not available[name]:
            raise RuntimeError(f"Step {step} 图层 {name} 缺少 gROWlayer_type，无法确认层类型。")
        if expected is not None and expected.get(name) != available[name]:
            raise RuntimeError(f"Step {step} 图层 {name} 类型已变化（{expected.get(name) or '未知'} → "
                               f"{available[name]}），请刷新后重新选层。")
    occupied = {name.casefold(): name for name in available}
    drilling = set(drill_layers(matrix))
    conflicts = [occupied[(name + suffix).casefold()] for name in layers for suffix in ("_", "+++")
                 if (suffix == "_" or name in drilling) and (name + suffix).casefold() in occupied]
    if conflicts:
        raise RuntimeError(f"临时层名已被占用：{'、'.join(conflicts)}。请核对图层归属，未删除已有层。")
    ambiguous = [name for name in layers if name.endswith("_") and name[:-1].casefold() in occupied]
    if ambiguous:
        raise RuntimeError(f"所选层 {'、'.join(ambiguous)} 与原层同时存在，可能是上次导出的临时层，请核对后再选层。")
    return {name: available[name] for name in layers}


def _step_column(info: Info, field: str, step: str) -> List[str]:
    if not isinstance(info, dict) or field not in info:
        raise RuntimeError(f"Step {step} 的 {field} 读取失败。")
    values = info[field]
    if isinstance(values, str):
        values = [values]
    if not isinstance(values, list) or not all(isinstance(value, str) for value in values):
        raise RuntimeError(f"Step {step} 的 {field} 数据无效。")
    return [value.strip() for value in values]


def _source_step(client: GenesisClient, job: str, step: str, *, direct_panel: bool = False) -> str:
    info = client.do_info(f"-t step -e {job}/{step} -d ATTR", units="mm")
    names = _step_column(info, "gATTRname", step)
    values = _step_column(info, "gATTRval", step)
    # 截断的 CSH 数组可能被解析为单个字符串，不能当成普通属性略过。
    if len(names) != len(values) or any(
            not name or any(c.isspace() or c in "()'\"" for c in name) for name in names):
        raise RuntimeError(f"Step {step} 属性名称与值不完整，无法判断从属关系。")
    source_fields = (".rotated_of", ".flipped_of")
    references = [value for name, value in zip(names, values) if name in source_fields]
    # 普通拼板可保留空的系统属性。空值与实际源并存时仍不能确定从属关系。
    if direct_panel and not any(references) and all(names.count(field) <= 1 for field in source_fields):
        return ""
    sources = {value.casefold(): value for value in references}
    if "" in sources or len(sources) > 1:
        raise RuntimeError(f"Step {step} 的旋转或翻转源为空或冲突，无法判断从属关系。")
    return next(iter(sources.values()), "")


def _sr_children(info: Info, step: str) -> List[str]:
    children = _step_column(info, "gSRstep", step)
    for field in ("gSRnx", "gSRny"):
        if field in info and len(_step_column(info, field, step)) != len(children):
            raise RuntimeError(f"Step {step} 的 S&R 引用与 {field} 行数不一致。")
    if any(not child for child in children):
        raise RuntimeError(f"Step {step} 的 S&R 子 Step 名称为空。")
    return children


def _plan_drill_steps(client: GenesisClient, job: str, steps: Sequence[str], current: str,
                      dedup: bool, notes: List[str]) -> Tuple[Tuple[str, ...], Tuple[str, ...]]:
    """只读遍历一次有效引用关系，分别返回可写目标和由内到外的同步顺序。"""
    actual = {name.casefold(): name for name in steps}
    if len(actual) != len(steps):
        raise RuntimeError(f"工单 {job} 有重名 Step，无法确认清孔对象。")
    roots: Dict[str, str] = {}
    visiting = set()
    sync: List[str] = []
    config = load_step_naming_config()
    pieces: List[str] = []
    roles: Dict[str, str] = {}

    def role_of(step: str) -> str:
        if step not in roles:
            matches = [role for role in STEP_ROLES if is_step_role(step, role, config)]
            if len(matches) > 1 or ROLE_ORIG in matches:
                raise RuntimeError(f"Step {step} 为原稿或命名角色冲突，已停止删除重孔。")
            roles[step] = matches[0] if matches else ""
        return roles[step]

    def visit(name: str, related: bool = True) -> str:
        step = actual.get(name.casefold())
        if not step:
            raise RuntimeError(f"工单 {job} 缺少引用的 Step {name}。")
        if any(char in step for char in ",=\r\n\0"):
            raise RuntimeError(f"工单 {job} 的引用 Step 名称包含无效的命令分隔符。")
        if step in visiting:
            raise RuntimeError(f"Step {step} 的 S&R 或从属关系存在循环。")
        if step in roots:
            return roots[step]
        visiting.add(step)
        # 命名回退只追溯源，不展开无关拼板。已请求的 SR 则必须明确返回子表。
        children: List[str] = []
        if related:
            sr = client.do_info(f"-t step -e {job}/{step} -d SR", units="mm")
            children = _sr_children(sr, step)
        # 只接受直接导出的拼板名，不把 pnl-90 等变体、子板或回退目标当作普通拼板。
        direct_panel = (step == current and step.lower() in config.candidates_for(ROLE_PNL)
                        and role_of(step) == ROLE_PNL)
        source = _source_step(client, job, step, direct_panel=direct_panel)
        if source:
            # 从属上一次同步的 S&R 可能已过期，只能沿真实源展开。
            root = visit(source, related)
            role = role_of(step) if dedup else ""
            if role and role_of(root) not in ("", role):
                raise RuntimeError(f"从属 Step {step} 与源 {root} 的角色冲突，已停止删除重孔。")
            if related:
                sync.append(step)
        else:
            root = step
            if dedup and role_of(step) == ROLE_EDIT and related:
                pieces.append(step)
            for child in children:
                child_root = visit(child)
                if dedup and child_root.casefold() != child.casefold() and not role_of(child_root):
                    # 从属链明确指向普通源时，不能再按全工单名称选择其他单片。
                    pieces.append(child_root)
        visiting.remove(step)
        roots[step] = root
        return root

    export_root = visit(current)
    if not dedup:
        notes.append("所选图层无钻孔层，跳过删除重孔")
        return (), tuple(sync)

    targets = list(pieces)
    if current == export_root:
        # 普通导出保留命名回退，从属导出只允许修改真实源及其关联单片。
        for role in (ROLE_EDIT, ROLE_PNL):
            if role == ROLE_EDIT and pieces:
                continue
            name = resolve_step_by_role(steps, role, config)
            if name:
                targets.append(visit(name, related=False))
            else:
                notes.append(f"{primary_step_name(role, config)}：工单无此 Step，跳过删除重孔")
    targets.append(export_root)
    return tuple(dict.fromkeys(targets)), tuple(sync)


class _ExportCleanup:
    """一次导出共用断连状态。未发出的恢复命令也要逐项告知操作者。"""

    def __init__(self, client: GenesisClient, errors: List[str]):
        self.client = client
        self.errors = errors
        self.disconnected = False

    def attempt(self, label, action, *args, **kwargs) -> None:
        if self.disconnected or self.client.communication_failed:
            self.errors.append(f"{label}（通信中断，未执行）")
            return
        try:
            action(*args, **kwargs)
        except Exception as exc:
            self.disconnected = isinstance(exc, _DISCONNECT) or self.client.communication_failed
            self.errors.append(f"{label}：{exc}")
            logger.error("钻带收尾失败，%s：%s", label, exc)


class OutputDrlService(ExportService):
    _format = "钻带"

    def __init__(self, client: GenesisClient, job: Optional[str] = None, step: Optional[str] = None,
                 export_root: Optional[str] = None, *, deployment: Optional[Path] = None):
        super().__init__(client, job, step, export_root)
        self._context: Optional[OutputDrlContext] = None
        # 只由独立站启动端注入，界面输入的机台名和 RPC 请求不能自行启用试验部署。
        self._deployment = deployment

    def load_context(self) -> OutputDrlContext:
        data = self._export_context(default_job_drill_dir)
        self._context = OutputDrlContext(*data, _DEFAULT_MACHINE if self._deployment is None else PROTOTYPE_MACHINE)
        return self._context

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

    def _registration(self, job: str, step: str, request: OutputDrlRequest) -> DrillRegistration:
        limits = self._client.do_info(f"-t step -e {job}/{step} -d PROF_LIMITS", units="mm")
        return DrillRegistration.from_profile(
            limits, format_drill_scale(request.x_scale), format_drill_scale(request.y_scale),
            request.angle, request.mirror,
        )

    def _confirm_nc(self, job: str, step: str, temp: str) -> None:
        current = self._client.checked_com("ncd_get_current").casefold().split()
        if current != [part.casefold() for part in (job, step, temp, temp)]:
            raise RuntimeError(f"当前 NC 工单、Step、层或 Set 与 {job}/{step}/{temp} 不符。")

    def _read_repeat(self, job: str, step: str, layer: str) -> DrillRepeat:
        query = f"-t step -e {job}/{step} -d SR"
        mm, inch = (self._client.do_info(query, units=u) for u in ("mm", "inch"))
        children = _sr_children(mm, step)
        if (len(children) != 1 or _sr_children(inch, step) != children
                or not re.fullmatch(r"[A-Za-z0-9_+-]+", children[0]) or children[0].casefold() == step.casefold()):
            raise ValueError("无法用单个直接子 Step 复核双单位坐标。")
        child = f"-t layer -e {job}/{children[0]}/{layer} -d FEATURES -o break_sr"
        local = f"-t layer -e {job}/{step}/{layer} -d FEATURES"
        return DrillRepeat(mm, inch, *(self._client.do_info_text(q, units=u)
                                      for q in (child, local) for u in ("mm", "inch")))

    def _nc_table(self, path: Path) -> str:
        # 仅在本批独占目录中新建报告，禁止读回上次或其他层的遗留数据。
        _check_export_slot(path)
        self._client.checked_com("ncd_tools_table", stage=1, split=1, path=path.as_posix())
        try:
            info = path.lstat()
            if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
                    or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
                raise RuntimeError("NC 刀表不是独立普通文件。")
            text = path.read_text(encoding=ENCODING)
            path.unlink()
            return text
        except OSError as exc:
            raise RuntimeError(f"NC 刀表读取或清理失败：{exc}") from exc

    def _export_layer(self, job: str, step: str, layer: str, path: Path, request: OutputDrlRequest,
                      original_work: str, cleanup: _ExportCleanup, layer_types: Dict[str, str]) -> Optional[_DrillEvidence]:
        temp = f"{layer}_"
        # 清重孔、同步从属 Step 与创建之间矩阵可能变化。创建未确认时绝不能按名字补删。
        _check_layers(step, request.layers, self._client.list_layers(job, strict_types=True), layer_types)
        created = False
        creating = False
        try:
            self._work_layer(layer)
            creating = True
            self._client.checked_com("create_layer", ins_layer="", layer=temp, context="misc", polarity="positive", type="signal")
            created = True
            self._client.checked_com("matrix_layer_type", layer=temp, type="drill", matrix="matrix", job=job)
            self._client.checked_com("flatten_layer", target_layer=temp, source_layer=layer)
            self._work_layer(temp)
            if self._deployment is None:
                try:
                    query = f"-t layer -e {job}/{step}/{temp}"
                    features = self._client.do_info_text(query + " -d FEATURES", units="mm")
                    inch_features, source_tools, font = None, "", b""
                    if request.machine.strip() == _DEFAULT_MACHINE:
                        inch_features = self._client.do_info_text(query + " -d FEATURES", units="inch")
                        if not inch_features:
                            raise ValueError("缺少英寸 FEATURES。")
                        if "#T " in features or "r1299.97 " in features:
                            source_tools = self._client.do_info_text(query + " -d TOOL -o break_sr", units="mm")
                        if "#T " in features:
                            font = read_drill_font()
                except OSError as exc:
                    raise RuntimeError(f"展平层 FEATURES 读取失败：{exc}") from exc
            self._client.checked_com("ncset_cur", ncset="", layer=temp, step=step, job=job)
            self._client.checked_com("ncset_cur", ncset=temp, layer=temp, step=step, job=job)
            if self._deployment is None:
                self._confirm_nc(job, step, temp)
            self._client.checked_com("ncd_set_machine", thickness=0, machine=request.machine.strip())
            self._client.checked_com("ncset_units", units="mm")
            self._client.checked_com("ncd_auto_all", create_drill="no")
            self._client.checked_com(
                "ncd_register", xscale=format_drill_scale(request.x_scale), yorigin=0, yoff=0, yscale_o=0,
                xorigin=0, xoff=0, yscale=format_drill_scale(request.y_scale), version=1,
                mirror="yes" if request.mirror else "no", angle=request.angle, xscale_o=0,
            )
            self._client.checked_com("ncd_cre_drill")
            _check_export_slot(path)
            self._client.checked_com("ncd_ncf_export", stage=1, name=path.name, dir=path.parent.as_posix(), split=1)
            if self._deployment is None:
                self._confirm_nc(job, step, temp)
                table = self._nc_table(path.parent / f"xytd_nc_{request.layers.index(layer)}.txt")
                self._confirm_nc(job, step, temp)
                return _DrillEvidence(job, features, table, inch_features, source_tools, font)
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
                       registration: Optional[DrillRegistration]) -> Dict[Path, bytes]:
        client = self._client
        digests = {}
        original_units = client.checked_com("get_units").strip().lower()
        if original_units not in ("mm", "inch"):
            raise RuntimeError("无法确认 Genesis 当前单位，已停止导出。")
        original_work = client.checked_com("get_work_layer").strip()
        cleanup = _ExportCleanup(client, errors)
        try:
            if original_units != "inch":
                self._set_units("inch")
            for index, layer in enumerate(request.layers):
                path = directory / filenames[index]
                try:
                    # 从属同步可能改变导出 Step 的 Profile。每层展平前确认仍是本批注册边界。
                    if registration is not None and self._registration(job, step, request) != registration:
                        raise RuntimeError("清重孔或同步后 Profile 边界已变化，请刷新工单。")
                    evidence = self._export_layer(job, step, layer, path, request, original_work, cleanup, layer_types)
                    if errors:
                        break
                    _check_manifest(directory, filenames[:index + 1])
                    digests[path] = _validate_drl(path, registration, layer + "_", evidence,
                                                  lambda: self._read_repeat(job, step, layer))
                except (OSError, RuntimeError, ValueError, EOFError) as exc:
                    raise RuntimeError(f"图层 {layer}，钻带内容未核验通过，已停止交付：{exc}") from exc
        except _DISCONNECT:
            cleanup.disconnected = True
            raise
        finally:
            if original_units != "inch":
                cleanup.attempt(f"单位 {original_units} 恢复未确认", self._set_units, original_units)
        return digests

    def _dedup_before_output(self, job: str, steps: Sequence[str], layer_types: Dict[str, str],
                             targets: Sequence[str], layers: Tuple[str, ...], notes: List[str]) -> Tuple[bool, str]:
        """逐 Step 复核钻孔层，保留已处理的对象和首次失败。"""
        def read_matrix(job: str, step: str) -> Sequence[LayerMeta]:
            matrix = self._client.list_layers(job, strict_types=True)
            _check_layers(step, tuple(layer_types), matrix, layer_types)
            return matrix

        service = DeleteDupHoleService(self._client, metadata=(steps, layer_types), read_matrix=read_matrix)
        started = False
        for step in targets:
            result = service.run(DeleteDupHoleRequest(job=job, step=step, layers=layers))
            started = started or service.checklist_attempted
            if not result.ok:
                return started, f"删除重孔前置失败，已中止钻带输出（{step}/{'、'.join(layers)}）\n{result.message}"
            notes.append(f"{step}：{'、'.join(layers)} 已删除重孔")
            logger.info("钻带输出前删除重孔完成：%s %s", step, layers)
        return started, ""

    def run(self, request: OutputDrlRequest, *,
            expected_layer_types: Optional[Dict[str, str]] = None) -> OutputDrlResult:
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
        stack = ExitStack()
        export_dir = None
        try:
            filenames = tuple(build_drill_filename(job, layer, request.x_scale, request.y_scale)
                              for layer in request.layers)
            " ".join(values + filenames).encode(ENCODING)
            expected_digest = self._check_machine(request)
            check_drl_output(target, job, filenames, auto_sort=request.auto_sort, scaled=scaled)
            exported = tuple(sorted(filenames))
            targets = drl_output_paths(target, job, exported, auto_sort=request.auto_sort, scaled=scaled)
            originals = snapshot_drl_targets(targets)
            # 无论是否分拣，清重孔之前就要落实本批独占的空目录。
            export_dir = stack.enter_context(genesis_export_tempdir())
            if any(export_dir.iterdir()):
                raise RuntimeError(f"钻带中转目录非空，已停止导出：{export_dir}")
            with client.command_scope(errors):
                steps = client.list_steps(job)
                if step not in steps:
                    raise RuntimeError(f"工单 {job} 中不存在 Step {step}。")
                matrix = client.list_layers(job, strict_types=True)
                if self._context and self._context.job.casefold() == job.casefold():
                    expected_layer_types = {row.name: row.layer_type for row in self._context.layers}
                layer_types = _check_layers(step, request.layers, matrix, expected_layer_types)
                drilling = set(drill_layers(matrix))
                layers = tuple(name for name in request.layers if name in drilling)
                clean_steps, sync_steps = _plan_drill_steps(client, job, steps, step, bool(layers), dedup_notes)
                registration = None
                if self._deployment is None:
                    try:
                        registration = self._registration(job, step, request)
                    except (OSError, RuntimeError, ValueError, EOFError) as exc:
                        raise RuntimeError(f"钻带内容未核验，无法确认注册边界：{exc}") from exc
                dedup_started, dedup_error = self._dedup_before_output(
                    job, steps, layer_types, clean_steps, layers, dedup_notes,
                )
                if dedup_error:
                    raise RuntimeError(dedup_error)
                client.sync_dependent_steps(job, step, dependent_steps=sync_steps)
                client.open_step(job, step)
                digests = self._export_layers(job, step, export_dir, filenames, request, errors, layer_types,
                                              registration)
            # command_scope 退出时才报告 VON 恢复结果。收尾不完整时绝不发布。
            if not errors:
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
            logger.error("%s/%s %s", job, step, failure)
            return OutputDrlResult(False, output_dir, files, failure, sorted_paths)
        message = "钻带导出完成"
        if dedup_notes:
            message += "\n" + "\n".join(dedup_notes)
        return OutputDrlResult(True, output_dir, files, message, sorted_paths)
