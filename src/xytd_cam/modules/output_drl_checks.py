"""钻带交付、源层与 Step 关系表的只读校验。"""

from __future__ import annotations

import hashlib
import logging
import stat
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

from xytd_cam.modules.drl.basics import parse_drl
from xytd_cam.modules.drl.compare import DrillFinding
from xytd_cam.modules.drl.drl_machine import MACHINE
from xytd_cam.modules.drl.machine_runtime import verify_groups
from xytd_cam.modules.drl.measured import needs_measured_preflight
from xytd_cam.modules.drl.measured import needs_split
from xytd_cam.modules.drl.measured import needs_via
from xytd_cam.modules.drl.selection import read_drill_font
from xytd_cam.modules.drl.review import (
    check_fractional_origin, check_source_layer, check_xytd_output, registration_risk, report_failure,
)
from xytd_cam.modules.drl.review import ReviewLayer
from xytd_cam.modules.drl.registration import _decimal, _feature_attr_tokens, _lines
from xytd_cam.modules.drl.selection import DUAL_UNIT_MACHINES, check_xytd_matrix, check_xytd_scope, is_empty_drill_layer
from xytd_cam.modules.drl.verify import (
    DrillRegistration, _ROUND_SYMBOL_RE, _split_feature_body, has_drill_text, verify_drl,
)
from xytd_cam.core.genesis_client import GenesisClient, Info
from xytd_cam.core.step_naming import (
    ROLE_EDIT, ROLE_ORIG, ROLE_PNL, STEP_ROLES, StepNamingConfig, is_step_role, primary_step_name,
    resolve_step_by_role,
)
from xytd_cam.modules.delete_dup_hole import drill_layers
from xytd_cam.modules.output_drl_format import format_drill_scale
from xytd_cam.contracts import LayerMeta, OutputDrlRequest


logger = logging.getLogger("xytd_cam.modules.output_drl")
_CANNED_TEXT_TARGET_UM = Decimal("400")
_CANNED_TEXT_TARGET_SYM = "r400"


def _count_feature_records(features: str, layer: str) -> int:
    return sum(1 for line in _lines(features, layer) if line.strip())


def _canned_text_pads_to_normalize(features: str, layer: str) -> Tuple[int, Tuple[str, ...]]:
    """仅识别正极性、非镀且直径不是 400 µm 的钻字圆孔。"""
    count = 0
    symbols = set()
    for line in _lines(features, layer):
        if not line.strip():
            continue
        body, _, attrs = line.partition(";")
        if not attrs:
            continue
        parts, _ = _split_feature_body(body)
        if len(parts) not in (6, 8) or parts[0] not in ("#P", "P") or parts[4] != "P":
            continue
        symbol = parts[3]
        if not _ROUND_SYMBOL_RE.fullmatch(symbol):
            continue
        size = _decimal(symbol[1:], "图元刀径")
        if size == _CANNED_TEXT_TARGET_UM:
            continue
        tokens = _feature_attr_tokens(attrs)
        if ".canned_text" in tokens and ".drill=non_plated" in tokens:
            if size <= 0 or any(t.startswith(".drill=") and t != ".drill=non_plated" for t in tokens):
                raise ValueError("钻字圆孔刀径或镀别无效。")
            count += 1
            symbols.add(symbol)
    return count, tuple(sorted(symbols))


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
    normalized_canned_text: Tuple[str, ...] = ()
    machine: str = ""
    converted_sources: tuple[str, ...] = ()
    converted_pads: tuple[str, ...] = ()


def _validate_drl(path: Path, registration: Optional[DrillRegistration], temp: str,
                  evidence: Optional[_DrillEvidence], read_repeat=None, *, record: ReviewLayer | None = None) -> bytes:
    # 同一份原始字节用于回读和交付核验，不对换行或坐标做任何转换。
    data = path.read_bytes()
    digest = hashlib.sha256(data)
    if record is not None:
        record.data = data
        record.stage = "verify"

    def capture_repeat():
        proof = read_repeat()
        if record is not None:
            record.repeat = proof
        return proof

    try:
        drl = parse_drl(data, path.name)
        if registration is not None:
            if evidence is None:
                raise ValueError("缺少同批钻层核验数据。")
            verify_drl(drl, temp, evidence.features, evidence.table, registration,
                       inch_features=evidence.inch_features, source_tools=evidence.source_tools,
                       numbered_tools=record.numbered_tools if record is not None else None,
                       job=evidence.job, font=evidence.font, read_repeat=capture_repeat if read_repeat else None,
                       findings=record.findings if record is not None else None, xytd=evidence.machine == MACHINE)
            if evidence.machine == MACHINE:
                proof = dict(inch_features=evidence.inch_features,
                             numbered_tools=record.numbered_tools if record is not None else None)
                verify_groups(evidence.source_tools, evidence.features, evidence.table, **proof)
                check_xytd_output(drl, record.findings if record is not None else None,
                                  source=evidence.source_tools, features=evidence.features, table=evidence.table, **proof)
            if record is not None:
                details = [issue.message for issue in record.findings]
                if record.normalized:
                    details.append(f"临时层钻字圆孔 {', '.join(record.normalized)} 已规范为 r400。")
                logger.info("钻带核验通过 图层 %s DRL SHA256=%s %s", record.name, digest.hexdigest(),
                            " ".join(details) or "刀表、加工数、孔位、槽端点及尾孔核对一致。")
    except (ValueError, RuntimeError):
        if evidence is not None:
            logger.error("钻带核验失败 %s 注册=%s DRL SHA256=%s NC刀表=%s",
                         path.name, registration, digest.hexdigest(), evidence.table,
                         extra={"drl_nc_table": (path.name, evidence.table)})
        raise
    return digest.digest()


def _read_registration(client: GenesisClient, job: str, step: str, request: OutputDrlRequest) -> DrillRegistration:
    limits = client.do_info(f"-t step -e {job}/{step} -d PROF_LIMITS", units="mm")
    return DrillRegistration.from_profile(
        limits, format_drill_scale(request.x_scale), format_drill_scale(request.y_scale),
        request.angle, request.mirror,
    )


def _empty(client: GenesisClient, job: str, step: str, layer: str) -> bool:
    query = f"-t layer -e {job}/{step}/{layer}"
    tools = client.do_info_text(query + " -d TOOL -o break_sr", units="mm")
    features = client.do_info_text(query + " -d FEATURES -o break_sr", units="mm")
    return is_empty_drill_layer(layer, features, tools)


def _drill_matrix(client: GenesisClient, request: OutputDrlRequest, *, before_export: bool = False):
    job = request.job.strip()
    if request.machine.strip() == MACHINE:
        check_xytd_scope(job, request.step.strip(), request.layers, request.angle, request.mirror,
                         request.x_scale, request.y_scale)
        matrix = client.list_layers(job, strict_metadata=True, fresh=True)
        check_xytd_matrix(matrix, job=job, empty=lambda name: _empty(client, job, request.step.strip(), name),
                          read_matrix=lambda: client.do_info(f"-t matrix -e {job}/matrix -d ROW", units="mm"))
        return matrix
    if request.board_layers and not before_export:
        return client.list_layers(job, strict_metadata=True, fresh=True)
    return client.list_layers(job, strict_types=True)


def _preflight_layers(client: GenesisClient, request: OutputDrlRequest, registration: DrillRegistration,
                      records: list[ReviewLayer], *, stale: bool, panel: bool, stats=None) -> None:
    """同次只读预检收集各层独立问题。宿主读取失败立即停止，禁止继续访问失联的管道。"""
    machine = request.machine.strip()
    risk = registration_risk(registration, machine, fractional=stale, panel=panel)
    fractional = "" if risk else registration_risk(registration, machine, fractional=True, panel=panel)
    if stale and not risk:
        return
    messages = []
    for name in request.layers:
        row = ReviewLayer(name, "preflight")
        query = f"-t layer -e {request.job.strip()}/{request.step.strip()}/{name}"
        if risk:
            row.findings.append(DrillFinding("review", risk, shared=True))
        if not stale:
            try:
                row.source_tools = client.do_info_text(query + " -d TOOL -o break_sr", units="mm")
                row.features = client.do_info_text(query + " -d FEATURES -o break_sr", units="mm")
                if machine == MACHINE and any(check(row.source_tools) for check in (
                        needs_measured_preflight, needs_via, needs_split)):
                    row.inch_features = client.do_info_text(query + " -d FEATURES -o break_sr", units="inch")
            except (OSError, RuntimeError, ValueError, EOFError) as exc:
                row.findings.append(DrillFinding("review", f"{exc} 请核对源层回显和连接。"))
                records.append(row)
                messages.append(f"图层 {name}，{exc}")
                break
            try:
                check_source_layer(row, lt=machine in DUAL_UNIT_MACHINES, xytd=machine == MACHINE)
            except ValueError as exc:
                row.reject(str(exc))
                messages.append(f"图层 {name}，{row.explain(str(exc))}")
            else:
                if stats is not None:
                    stats.capture(name, row.features)
            if fractional and not row.findings:
                try:
                    if row.inch_features is None:
                        row.inch_features = client.do_info_text(query + " -d FEATURES -o break_sr", units="inch")
                    if has_drill_text(row.features):
                        row.font = read_drill_font()
                    check_fractional_origin(row, request.job.strip(), registration, fractional, xytd=machine == MACHINE)
                except (OSError, RuntimeError, ValueError, EOFError) as exc:
                    row.reject(f"{exc} 请核对源层双单位回显、字体和连接。")
                    records.append(row)
                    messages.append(f"图层 {name}，{exc}")
                    break
                if row.findings:
                    messages.append(f"图层 {name}，{row.findings[0].message}")
        if row.findings:
            records.append(row)
    if records:
        if risk:
            messages = messages[:2] + [f"图层 {'、'.join(request.layers[:4])}，{risk}"]
        raise RuntimeError("导出前预检未通过（未执行删除重孔，工单未修改）：" + "；".join(messages[:3]))


def _record_failure(request, reg, records, failure, dedup, errors, panel):
    metadata = dict(job=request.job.strip(), step=request.step.strip(), machine=request.machine.strip(),
                    layers=request.layers, sx=format(reg.x_scale, "f"), sy=format(reg.y_scale, "f"), angle=reg.angle,
                    mirror=reg.mirror, bounds=[format(v, "f") for v in reg.profile_bounds],
                    dedup=dedup, failure=failure, panel=panel,
                    complete=not errors and len(records) == len(request.layers)
                    and all(r.stage == "verify" for r in records))
    return report_failure(metadata, records, Path(request.output_dir.strip()))


def _reject_layer(records: list[ReviewLayer], layer: str, path: Path, reason: str) -> str:
    if not records or records[-1].name != layer:
        return reason
    records[-1].reject(f"{reason} 请核对同批钻带、NC 刀表和图元。")
    _retain_unverified(path, records[-1])
    return records[-1].explain(reason)


def _retain_unverified(path: Path, record: ReviewLayer) -> None:
    """只取本层新导出的独立普通文件。刀表或命令链不完整时，即使有字节也不能放行。"""
    if record.data is not None:
        return
    try:
        info = path.lstat()
        if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
                or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
            return
        record.data = path.read_bytes()
    except OSError:
        logger.warning("未取得本次钻带隔离件 %s", path.name)


def _check_layers(step: str, layers: Sequence[str], matrix: Sequence[LayerMeta],
                  expected: Optional[Dict[str, str]] = None, *, check_text: bool = True) -> Dict[str, str]:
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
    suffixes = ("_", "+++", "_txt_") if check_text else ("_", "+++")
    conflicts = [occupied[(name + suffix).casefold()] for name in layers for suffix in suffixes
                 if (suffix != "+++" or name in drilling) and (name + suffix).casefold() in occupied]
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


def _source_step(client: GenesisClient, job: str, step: str) -> str:
    info = client.do_info(f"-t step -e {job}/{step} -d ATTR", units="mm")
    names = _step_column(info, "gATTRname", step)
    values = _step_column(info, "gATTRval", step)
    # 截断的 CSH 数组可能被解析为单个字符串，不能当成普通属性略过。
    if len(names) != len(values) or any(
            not name or any(c.isspace() or c in "()'\"" for c in name) for name in names):
        raise RuntimeError(f"Step {step} 属性名称与值不完整，无法判断从属关系。")
    source_fields = (".rotated_of", ".flipped_of")
    references = [value for name, value in zip(names, values) if name in source_fields]
    # 未使用的另一种变换可以留空，但不能把同一属性的重复行当作两种变换。
    if "" in references and any(names.count(field) > 1 for field in source_fields):
        raise RuntimeError(f"Step {step} 的旋转或翻转来源属性重复且含空值，无法判断从属关系。")
    sources = {value.casefold(): value for value in references if value}
    if len(sources) > 1:
        raise RuntimeError(f"Step {step} 的旋转或翻转来源冲突，无法判断从属关系。")
    return next(iter(sources.values()), "")


def _sr_children(info: Info, step: str) -> List[str]:
    children = _step_column(info, "gSRstep", step)
    for field in ("gSRnx", "gSRny"):
        if field in info and len(_step_column(info, field, step)) != len(children):
            raise RuntimeError(f"Step {step} 的 S&R 引用与 {field} 行数不一致。")
    if any(not child for child in children):
        raise RuntimeError(f"Step {step} 的 S&R 子 Step 名称为空。")
    return children


def _resolve_drill_steps(
    client: GenesisClient, job: str, steps: Sequence[str], current: str,
    dedup: bool, notes: List[str], config: StepNamingConfig,
) -> Tuple[Tuple[str, ...], Tuple[str, ...]]:
    actual = {name.casefold(): name for name in steps}
    if len(actual) != len(steps):
        raise RuntimeError(f"工单 {job} 有重名 Step，无法确认清孔对象。")
    roots: Dict[str, str] = {}
    visiting = set()
    sync: List[str] = []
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
        source = _source_step(client, job, step)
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
            role = role_of(step) if dedup else ""
            if dedup and related and (
                role == ROLE_EDIT
                or (not role and not children and step.casefold() != current.casefold() and not role_of(current))
            ):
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
    if current.casefold() == export_root.casefold() and role_of(current):
        # 标准角色普通导出保留命名回退；非标准 Step 和从属导出仅清理自身及真实关联子板。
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
