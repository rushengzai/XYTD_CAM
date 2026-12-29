"""原稿上下文、临时层、轮廓路径和图层快照。"""
from __future__ import annotations

import hashlib
import logging
import math
import os
import re
from collections import Counter, defaultdict, deque
from contextlib import contextmanager
from dataclasses import dataclass
from itertools import chain, groupby
from pathlib import Path
from typing import Optional, Sequence, Tuple

from xytd_cam.contracts import LayerMeta, OriginContext, OriginRequest
from xytd_cam.core.gateway_client import configured_genesis_dir
from xytd_cam.core.step_naming import (
    ROLE_EDIT, ROLE_ORIG, ROLE_PNL, load_step_naming_config, primary_step_name, resolve_step_by_role,
)

# 轮廓计算按需导入，避免 geometry 加载原稿服务时循环依赖。


def plus_layers(layers: Sequence[LayerMeta]) -> Tuple[str, ...]:
    return tuple(layer.name for layer in layers if re.search(r"[^+]\+{3}\Z", layer.name))


def copper_layers(layers: Sequence[LayerMeta]) -> Tuple[LayerMeta, ...]:
    return tuple(layer for layer in layers
                 if layer.context.strip().lower() == "board"
                 and layer.layer_type.strip().lower() in ("signal", "mixed")
                 and layer.name.strip() and not layer.name.lower().startswith("xytd_")
                 and not layer.name.endswith("+++"))


def temporary_name(client, job: str, kind: str) -> str:
    return temporary_names(client, job, (kind,))[0]


def temporary_names(client, job: str, kinds: Sequence[str]) -> Tuple[str, ...]:
    """一次分配只读一份实时矩阵。已分配名称在本批次内也视为占用。"""
    if any(not re.fullmatch("[a-z0-9]{1,6}", kind) for kind in kinds):
        raise ValueError("临时层用途无效。")
    names = {layer.name.casefold() for layer in client.list_layers(job)}
    allocated = []
    for kind in kinds:
        for _ in range(16):
            name = f"xytd_{kind}_{os.urandom(4).hex()}"
            if name not in names:
                names.add(name)
                allocated.append(name)
                break
        else:
            raise RuntimeError("无法分配独立的临时层名称。")
    return tuple(allocated)


def fingerprint(*values) -> str:
    return hashlib.sha256(repr(values).encode("utf-8")).hexdigest()


def live_editor(client):
    return client.get_active_context(live=True)


def require_active(client, job: str, step: str) -> None:
    current_job, current_step = live_editor(client)
    if (current_job.casefold(), current_step.casefold()) != (job.casefold(), step.casefold()):
        raise RuntimeError("活动料号或 Step 已切换，已停止操作，请检查并刷新。")


def load_origin_context(client, job=None, step=None, preferred=None, action="", *, resume_keys=()) -> OriginContext:
    steps = ()
    try:
        job, active = (client.resolve_context(job, step) if job or step else live_editor(client))
        steps = tuple(client.list_steps(job))
        names = {s.casefold(): s for s in steps}
        config = load_step_naming_config()
        if action in ("select_pad", "delete_plus_layers"):
            preferred = active
        source = (names.get(preferred.casefold(), "") if preferred
                  else resolve_step_by_role(steps, ROLE_ORIG, config) or "")
        if action == "prepare_origin" and not preferred and resume_keys:
            # 原稿默认按角色定位，可能与编辑器当前 Step 不同。不要因自动预览切回旧进度。
            key = job.strip().casefold(), active.strip().casefold()
            if key in resume_keys:
                source = names.get(key[1], "")
            elif (key[0], source.casefold()) in resume_keys:
                source = ""
        if action == "delete_plus_layers":
            layers = tuple(client.list_layers(job, check_optional_metadata=True))
        else:
            layers = tuple(client.list_layers(job))
        outline = next((l.name for l in layers if l.name.casefold() == "gko"), "")
        existing = resolve_step_by_role(steps, ROLE_EDIT, config)
        target = existing or primary_step_name(ROLE_EDIT, config)
        work = ""
        if action == "select_pad":
            status, answer = client.com("get_work_layer")
            if status == "0":
                work = next((l.name for l in layers if l.name.casefold() == answer.strip().casefold()), "")
            if not work:
                raise ValueError("请先在 Genesis 指定工作层。")
        error = "" if source else "请选择要处理的 Step。"
        return OriginContext(job, source, steps, layers, outline, target, bool(existing), work, error)
    except (ValueError, RuntimeError, OSError) as exc:
        return OriginContext(job or "", "", steps, error_message=str(exc))


def validate_origin(client, request: OriginRequest) -> OriginContext:
    context = load_origin_context(client, preferred=request.step, action=request.action)
    if not context.ready:
        raise ValueError(context.error_message or "未找到活动工单。")
    if context.job != request.job or context.step != request.step:
        raise ValueError("当前料号或 Step 已变化，请刷新后重新确认。")
    names = {l.name for l in context.layers}
    if (request.outline and request.outline not in names) or not names.issuperset(request.layers):
        raise ValueError("目标图层已变化，请刷新后重新确认。")
    return context


def find_profile_path(profile_root: Optional[Path], job: str, step: str) -> Optional[Path]:
    relative = Path(job) / "steps" / step / "profile"
    roots = [profile_root]
    if jobs := os.environ.get("XYTD_GENESIS_JOBS_DIR"):
        roots.extend((Path(jobs), Path(jobs) / "fw" / "jobs"))
    for root in roots:
        if root and (root / relative).is_file():
            return root / relative
    for root in (os.environ.get("GENESIS_DIR"), configured_genesis_dir(), "C:/genesis", "D:/genesis", "E:/genesis"):
        if root and (candidate := Path(root) / "fw" / "jobs" / relative).is_file():
            return candidate
    return None


def load_step_context(service, step, context_type, read, logger, operation, *,
                      live=False, catch_eof=False, preferred_pnl=""):
    """仅在 Step 核对成功后读取业务数据，失败时保留已确定的工单和 Step。"""
    job = step_hint = ""
    client = service._client
    errors = (OSError, RuntimeError, ValueError)
    if catch_eof:
        errors += (EOFError,)
    try:
        if live and service._job is None and service._step is None:
            job, active = client.get_active_context(live=True)
        else:
            job, active = client.resolve_context(
                service._job, service._step,
                error_message="未检测到当前打开的料号 Step，请先在 Genesis 中打开工单。",
            )
        requested = (step or "").strip()
        target, steps = client.resolve_step_context(
            job, active, preferred=requested or preferred_pnl, strict=True,
        )
        extra = {}
        if preferred_pnl:
            pnl = resolve_step_by_role(steps, ROLE_PNL)
            extra["pnl_available"] = bool(pnl)
            if not requested:
                target = pnl or target
        if requested and target.casefold() != requested.casefold():
            return context_type(job, requested, steps, **extra,
                                error_message=f"工单 {job} 中不存在 Step {requested}。")
        step_hint = target
        return read(job, target, steps, **extra)
    except errors as exc:
        logger.exception(f"读取{operation}上下文失败")
        return context_type(job, step_hint, error_message=str(exc))


logger = logging.getLogger("xytd_cam.modules.origin.translation")
_TOL = 0.0001  # mm
_PROFILE_JOINT_LIMIT = 0.0005  # mm，仅限最终 Profile 圆弧接点沿轮廓的微调
_FEATURE = re.compile(r"^(?:#\d+\s+)?(?:#([A-Z]+)|(L|A|P|T|B|S|OB|OS|OC|OE|SE))(?=\s|;|$)")
_LENGTHS = {"L": 4, "A": 6, "P": 2, "T": 2, "B": 2, "OB": 2, "OS": 2, "OC": 4,
            "S": 0, "OE": 0, "SE": 0}
_BOUNDARY = {"OB", "OS", "OC", "OE", "SE"}
_MASK256 = (1 << 256) - 1


@dataclass(frozen=True)
class LayerDigest:
    """整层图元的 O(1) 流式摘要：同连续极性段内允许换序，跨极性或极性不明严守顺序。"""

    count: int
    sha256: str


def _iter_records(lines, extras=False):
    for raw in lines:
        line = raw.strip()
        m = _FEATURE.match(line)
        if not m:
            continue
        kind = m[1] or m[2]
        if extras and kind in _BOUNDARY | {"L", "A", "S"}:
            continue
        tail = line[m.end():].strip()
        yield (kind + " " + tail).rstrip()


def _records(text, extras=False):
    return tuple(_iter_records(text.splitlines(), extras=extras))


def _iter_layer_records(lines, layer):
    """单遍流式校验可选图层标题与每行记录合法性，不留存整层文本。"""
    header = f"### Layer - {layer.rsplit('/', 1)[-1]} features data ###".casefold()
    first_seen = False
    for raw in lines:
        line = raw.strip()
        if not line:
            continue
        if not first_seen:
            first_seen = True
            if line.casefold() == header:
                continue
        m = _FEATURE.match(line)
        if not m:
            raise ValueError("图元回读层名不符或含未知记录")
        kind = m[1] or m[2]
        tail = line[m.end():].strip()
        yield (kind + " " + tail).rstrip()


def _digest_items(items, headers=()):
    """按连续同极性段增量哈希：有极性段内多重集等价（O(1) 内存），无极性严守顺序。"""
    outer = hashlib.sha256()
    if headers:
        outer.update(b"H" + repr(tuple(headers)).encode("utf-8") + b"\0")
    total = 0
    active_sign = None
    run_count = run_sum = run_xor = 0

    def flush_run():
        nonlocal active_sign, run_count, run_sum, run_xor
        if run_count:
            outer.update(f"R:{active_sign}:{run_count}:".encode("ascii"))
            outer.update(run_sum.to_bytes(32, "big"))
            outer.update(run_xor.to_bytes(32, "big"))
            run_count = run_sum = run_xor = 0
        active_sign = None

    for item in items:
        total += 1
        sign = _geometry_polarity(item)
        h1 = hashlib.sha256(repr(item).encode("utf-8")).digest()
        if sign is None:
            flush_run()
            outer.update(b"O" + h1)
            continue
        if sign != active_sign:
            flush_run()
            active_sign = sign
        h2 = hashlib.sha256(b"2" + h1).digest()
        run_count += 1
        run_sum = (run_sum + int.from_bytes(h1, "big")) & _MASK256
        run_xor ^= int.from_bytes(h2, "big")
    flush_run()
    outer.update(f"C:{total}".encode("ascii"))
    return LayerDigest(total, outer.hexdigest())


def snapshot_digest(snapshot: "LayerSnapshot") -> LayerDigest:
    return _digest_items(snapshot.geometry, snapshot.headers)


def snapshot_digest_chain(*snapshots: "LayerSnapshot") -> LayerDigest:
    headers = tuple(sorted(h for snap in snapshots for h in snap.headers))
    return _digest_items(chain.from_iterable(snap.geometry for snap in snapshots), headers)


def layer_snapshot_from_lines(lines, layer):
    try:
        return LayerSnapshot.complete(_iter_layer_records(lines, layer))
    except ValueError as exc:
        raise RuntimeError(f"{layer} 图元复核失败：{exc}") from exc


def layer_digest_from_lines(lines, layer) -> LayerDigest:
    """单遍流式扫描并校验整层图元，返回 O(1) 轻量摘要（不构建整层 geometry 列表）。"""
    def _complete_geometries():
        for group in _groups(_iter_layer_records(lines, layer)):
            if len(group) == 1 and group[0].split()[0] == "S":
                raise ValueError("面图元缺少完整边界，无法安全复核")
            yield _geometry(group)

    try:
        return _digest_items(_complete_geometries())
    except ValueError as exc:
        raise RuntimeError(f"{layer} 图元复核失败：{exc}") from exc


def layer_snapshot(text, layer):
    return layer_snapshot_from_lines(text.splitlines(), layer)


def _groups(records):
    """OE 结束一条边界。面可含多个边界，SE、下一图元或文件末尾结束整个面。"""
    surface = []
    opened = False
    for number, row in enumerate(records, 1):
        kind = row.split(None, 1)[0]
        if kind not in _LENGTHS:
            raise ValueError(f"第 {number} 条为未知图元 {kind}")
        if kind not in _BOUNDARY:
            if opened:
                raise ValueError(f"第 {number} 条前的面边界缺少 OE")
            if surface:
                yield tuple(surface)
                surface = []
            if kind == "S":
                surface.append(row)
            else:
                yield (row,)
            continue
        if not surface:
            raise ValueError(f"第 {number} 条 {kind} 缺少面起点 S")
        if kind == "SE":
            if opened:
                raise ValueError(f"第 {number} 条 SE 前缺少 OE")
            yield tuple(surface)
            surface = []
            continue
        if kind == "OB":
            if opened:
                raise ValueError(f"第 {number} 条面边界重复开始")
            opened = True
        elif not opened:
            raise ValueError(f"第 {number} 条 {kind} 缺少 OB")
        elif kind == "OE":
            if surface[-1].split()[0] == "OB":
                raise ValueError(f"第 {number} 条为空面边界")
            opened = False
        surface.append(row)
    if opened:
        raise ValueError("最后一条面边界缺少 OE")
    if surface:
        yield tuple(surface)


def _polarity(kind, tail):
    # 面的极性紧随 S，线弧、PAD 和文字的极性在符号或字体之后。
    tokens = tail.partition(";")[0].split()
    index = 0 if kind == "S" else 1
    if len(tokens) > index and tokens[index] in ("P", "N"):
        return tokens[index]
    if kind == "P" and len(tokens) == 1:
        return "P"  # 兼容仅给出符号的普通焊盘
    return None


def _raw_polarity(group):
    kind = group[0].split(None, 1)[0]
    size = _LENGTHS[kind] + 1
    fields = group[0].split(None, size)
    return _polarity(kind, fields[size] if len(fields) > size else "")


def _geometry_polarity(item):
    first = item[0][0]
    return _polarity(first[0], first[1] if len(first) > 1 else "")


def _ordered(items, polarity):
    return [row for sign, run in groupby(items, polarity) for row in (sorted(run) if sign else run)]


def revision(records):
    """原稿版本不放宽坐标，不跨正负片边界重排。"""
    try:
        return fingerprint(_ordered(_groups(records), _raw_polarity))
    except ValueError:
        # 预览保留原始版本，写入前由完整解析报告具体图层及错误。
        return fingerprint(records)


def profile_edges(text):
    from .geometry import read_edges

    rows = _records(text)
    if not rows or any(row.split()[0] not in ("L", "A") for row in rows):
        raise ValueError("Profile 临时层缺少轮廓或含无法核对的图元")
    return read_edges("\n".join("#" + row for row in rows))


def _geometry(group):
    signature, coords = [], []
    for row in group:
        kind = row.split(None, 1)[0]
        n = _LENGTHS[kind]
        fields = row.split(None, n+1)
        if len(fields) < n + 1:
            raise ValueError(f"{kind} 图元坐标不完整")
        signature.append((kind, *fields[n+1:]))
        coords.extend(map(float, fields[1:n+1]))
    if not coords or not all(map(math.isfinite, coords)):
        raise ValueError("图元坐标无效")
    return tuple(signature), tuple(coords)


@dataclass(frozen=True)
class LayerSnapshot:
    count: int
    geometry: tuple
    headers: tuple = ()

    @classmethod
    def parse(cls, records):
        features, headers = [], []
        for group in _groups(records):
            if len(group) == 1 and group[0].split()[0] == "S":
                headers.append(group[0])
            else:
                features.append(_geometry(group))
        return cls(len(features) + len(headers), tuple(features), tuple(sorted(headers)))

    def expanded(self, outline):
        from .geometry import Edge, bounds

        if self.count != 1 or len(self.headers) != 1 or self.geometry:
            raise ValueError("面摘要与其他图元共存，无法逐面核对边界")
        if outline.headers or not outline.geometry:
            raise ValueError("临时展开缺少面轮廓")
        endpoints = Counter()
        seen = set()
        for key, points in outline.geometry:
            if key[0][0] not in ("L", "A"):
                raise ValueError("临时展开包含非轮廓图元")
            if key[0][0] == "A":
                edge, = _arcs(key, points)
                bounds((edge,))  # 拒绝半径异常的临时轮廓。
            else:
                edge = Edge(points[:2], points[2:4])
                if edge.a == edge.b:
                    raise ValueError("临时展开存在零长边")
            normal = edge.normalized()
            if normal in seen:
                raise ValueError("临时展开存在重叠边")
            seen.add(normal)
            endpoints.update((points[:2], points[2:4]))
        if any(count != 2 for count in endpoints.values()):
            raise ValueError("临时展开轮廓未闭合或存在分支")
        return LayerSnapshot(self.count, outline.geometry, self.headers)

    def digest(self):
        return fingerprint(self.count, self.headers, _ordered(self.geometry, _geometry_polarity))

    @classmethod
    def complete(cls, records):
        snapshot = cls.parse(records)
        if snapshot.headers:
            raise ValueError("面图元缺少完整边界，无法安全复核")
        return snapshot

    def matches(self, other, stage=""):
        reason = self.difference(other)
        if reason and stage:
            logger.error("%s：%s", stage, reason)
        return not reason

    def difference(self, other, *, for_copy=False):
        """返回首处无法核对的原因。单片复制允许固定字段间的分隔空白变化。"""
        if self.count != other.count:
            return f"图元数量变化，预期 {self.count}，实际 {other.count}"
        if self.headers != other.headers:
            return "面数量或面属性发生变化"
        if self.headers and (self.count != 1 or not self.geometry or not other.geometry):
            return "面摘要缺少可复核的轮廓"
        try:
            _match_layer(self.geometry, other.geometry)
        except ValueError:
            try:
                _match_layer(_direction_independent(self.geometry, for_copy),
                             _direction_independent(other.geometry, for_copy), reverse_lines=True)
            except ValueError as exc:
                return str(exc)
        return ""


def remaining_snapshot(
    original: LayerSnapshot, selected: LayerSnapshot, *,
    error_message: str = "选区与原层不一致或包含无法区分的重叠图元，已停止写回。",
) -> LayerSnapshot:
    """同形图元须全部选中或全部保留，保留其余图元的极性顺序和重数。"""
    remove, available = Counter(selected.geometry), Counter(original.geometry)
    if any(available[item] != count for item, count in remove.items()):
        raise RuntimeError(error_message)
    kept = tuple(item for item in original.geometry if item not in remove)
    return LayerSnapshot(len(kept), kept)


def _direction_independent(geometry, for_copy=False):
    """独立弧统一方向。直线在匹配时尝试两个方向，每条仍只占一个名额。"""
    records = []
    for key, coords in geometry:
        kind = key[0][0]
        if for_copy and kind in ("L", "A", "P") and len(key[0]) == 2:
            fields, sep, attrs = key[0][1].partition(";")
            key = ((kind, " ".join(fields.split()) + sep + attrs),)
        if kind == "A" and len(key[0]) == 2:
            fields, sep, attrs = key[0][1].partition(";")
            prefix, space, direction = fields.rstrip().rpartition(" ")
            if direction == "N":
                key = (("A", prefix + space + "Y" + sep + attrs),)
                coords = coords[2:4] + coords[:2] + coords[4:]
            elif direction == "Y":
                key = (("A", fields.rstrip() + sep + attrs),)
        records.append((key, coords))
    return records


def _error(a, b):
    return max(abs(x-y) for x, y in zip(a, b))


def _arcs(key, coords):
    """面内 OC 以上一个边界点为起点，独立弧自带起点。"""
    from .geometry import Edge

    offset = 0
    previous = ()
    for row in key:
        kind = row[0]
        n = _LENGTHS[kind]
        points = coords[offset:offset+n]
        if kind in ("A", "OC"):
            fields = row[1].partition(";")[0].split() if len(row) > 1 else ()
            direction = fields[-1] if fields else ""
            if direction not in ("Y", "N"):
                raise ValueError("弧方向不明确")
            start = points[:2] if kind == "A" else previous
            yield Edge(start, points[-4:-2], points[-2:], direction == "Y")
        if kind in ("OB", "OS", "OC"):
            previous = points[:2]
        offset += n


def _sweep(edge):
    cx, cy = edge.center
    start, end = (math.atan2(y - cy, x - cx) for x, y in (edge.a, edge.b))
    return ((start - end) if edge.cw else (end - start)) % math.tau


def _same_arcs(key, source, result):
    from .geometry import bounds

    for a, b in zip(_arcs(key, source), _arcs(key, result)):
        if ((a.a == a.b) != (b.a == b.b) or abs(_sweep(a) - _sweep(b)) >= math.pi
                or _error(bounds((a,)), bounds((b,))) > _TOL + 1e-12):
            return False
    return True


def _match_layer(expected, actual, *, before=None, reverse_lines=False):
    """逐段分配，禁止跨极性边界寻找同形候选，保留全层下标。"""
    if len(expected) != len(actual):
        raise ValueError(f"图元数量变化，预期 {len(expected)}，实际 {len(actual)}")
    match = {}
    start = 0
    for sign, rows in groupby(expected, _geometry_polarity):
        run = list(rows)
        end = start + len(run)
        found = actual[start:end]
        if any(_geometry_polarity(item) != sign for item in found):
            raise ValueError("图元极性或正负片绘制顺序发生变化")
        partial = _match(run, found, before=None if before is None else before[start:end],
                         layer=True, ordered=sign is None, reverse_lines=reverse_lines and sign is not None,
                         offset=start)
        match.update((start+i, start+j) for i, j in partial.items())
        start = end
    return match


def _match(expected, actual, *, before=None, layer=False, ordered=False, reverse_lines=False, offset=0):
    """同属性图元按首点分区，候选重叠时用增广路径重新分配，避免贪心误判。"""
    if len(expected) != len(actual):
        raise ValueError(f"图元数量变化，预期 {len(expected)}，实际 {len(actual)}")

    def oriented(key, p, q):
        if reverse_lines and key[0][0] == "L":
            rev = q[2:] + q[:2]
            if _error(p, rev) < _error(p, q):
                return rev
        return q

    def eligible(i, j):
        key, coords = expected[i]
        candidate = oriented(key, coords, actual[j][1])
        return ((before is None or before[i] != actual[j])
                and _error(coords, candidate) <= _TOL + 1e-12
                and (not layer or key[0][0] not in ("A", "S") or _same_arcs(key, coords, actual[j][1])))

    if all(k == m and eligible(i, i)
           for i, ((k, _), (m, _)) in enumerate(zip(expected, actual))):
        return dict(enumerate(range(len(actual))))
    if ordered:
        raise ValueError("极性不明确的图元顺序或内容变化")
    wanted, found = Counter(k for k, _ in expected), Counter(k for k, _ in actual)
    if wanted != found:
        missing = next(iter(wanted - found))
        added = next(iter(found - wanted))
        kind = missing[0][0]
        counts = f"同属性预期 {wanted[missing]}，实际 {found[missing]}"
        if kind != added[0][0]:
            raise ValueError(f"图元类型或数量变化，{kind} {counts}，另有多出的 {added[0][0]} 图元")
        if kind in ("L", "A", "P") and len(missing[0]) == len(added[0]) == 2:
            left, right = (row[0][1].partition(";")[0].split() for row in (missing, added))
            if left and right and left[0] != right[0]:
                raise ValueError(f"图元 {kind} 符号 {left[0]} {counts}，另有多出的 {right[0]} 图元")
        reason = {"S": "面属性或边界结构", "T": "文字内容或属性", "B": "条码内容或属性"}.get(kind, "属性或参数")
        raise ValueError(f"图元 {kind} {reason}变化，{counts}")

    def cell(point):
        return math.floor(point[0]/(2*_TOL)), math.floor(point[1]/(2*_TOL))

    bins = defaultdict(list)
    for j, (key, point) in enumerate(actual):
        bins[(key, *cell(point))].append(j)
        if reverse_lines and key[0][0] == "L" and cell(point) != cell(point[2:]):
            bins[(key, *cell(point[2:]))].append(j)
    def candidates(key, p):
        x, y = cell(p)
        for u in range(x-1, x+2):
            for v in range(y-1, y+2):
                yield from bins.get((key, u, v), ())

    owner, match = {}, {}
    for start, (key, point) in enumerate(expected):
        queue, parent = deque([start]), {}
        while queue:
            i = queue.popleft()
            p = expected[i][1]
            for j in candidates(key, p):
                if j in parent or not eligible(i, j):
                    continue
                parent[j] = i
                if j in owner:
                    queue.append(owner[j])
                    continue
                while j is not None:
                    i = parent[j]
                    previous = match.get(i)
                    owner[j], match[i] = i, j
                    j = previous
                break
            else:
                continue
            break
        else:
            if before is not None and before[start] in actual:
                raise ValueError(f"图元 {offset+start+1} 未移动或无法一一匹配")
            closest = min((oriented(key, point, q) for k, q in actual if k == key), key=lambda q: _error(point, q))
            label = f"图元 {offset+start+1} ({key[0][0]})"
            if _error(point, closest) <= _TOL + 1e-12:
                if layer and key[0][0] in ("A", "S") and not _same_arcs(key, point, closest):
                    raise ValueError(f"{label} 圆弧路径或边界变化")
                raise ValueError(f"{label} 无法一一匹配，请核对重叠图元数量")
            axis = max(range(len(point)), key=lambda a: abs(point[a]-closest[a]))
            raise ValueError(f"{label} 无法一一匹配，坐标项 {axis+1} "
                             f"预期 {point[axis]:.9f}，最近候选 {closest[axis]:.9f}，"
                             f"最大偏差 {_error(point, closest):.9f} mm，容差 {_TOL} mm")
    return match


_ERRORS = (ValueError, RuntimeError, OSError, EOFError, TypeError, KeyError, IndexError, OverflowError)


def read_profile_edges(client, job, step):
    """在调用方的毫米单位作用域内取边，临时层清理成功后才返回。"""
    with profile_route(client, job, step) as (_, edges):
        return edges


def _identity(client, job, name, before):
    rows = tuple(client.list_layers(job, strict_metadata=True, fresh=True))
    matching = [row for row in rows if row.name.casefold() == name]
    if (len(matching) != 1 or matching[0].name != name
            or tuple(row for row in rows if row.name != name) != before):
        raise RuntimeError("未检出唯一新增的轮廓层或矩阵已变化")
    row = matching[0]
    if (row.context, row.layer_type, row.side) != ("board", "rout", "none"):
        raise RuntimeError("轮廓层属性不符")
    matrix = client.do_info(f"-t matrix -e {job}/matrix -d ROW -p name+polarity", units="mm")
    names, signs = matrix.get("gROWname"), matrix.get("gROWpolarity")
    if (not isinstance(names, list) or not isinstance(signs, list) or len(names) != len(signs)
            or [n for n in names if n] != [item.name for item in rows] or signs[names.index(name)] != "positive"):
        raise RuntimeError("轮廓层极性未确认")
    return rows


def _read(client, job, step, name, steps):
    if tuple(client.list_steps(job, fresh=True)) != steps:
        raise RuntimeError("Step 列表已变化")
    for other in steps:
        if other == step:
            continue
        path = f"-t layer -e {job}/{other}/{name} -d "
        if (str(client.do_info(path + "FEAT_HIST", units="mm").get("gFEAT_HISTtotal")) != "0"
                or client.do_info_text(path + "FEATURES", units="mm").strip()
                != f"### Layer - {name} features data ###"):
            raise RuntimeError(f"{other}/{name} 无法确认空层")
    path = f"-t layer -e {job}/{step}/{name} -d "
    count = client.do_info(path + "FEAT_HIST", units="mm").get("gFEAT_HISTtotal")
    text = client.do_info_text(path + "FEATURES", units="mm")
    snapshot = layer_snapshot(text, name)
    edges = profile_edges(text)
    if str(count) != str(snapshot.count) or snapshot.count != len(edges):
        raise RuntimeError("轮廓图元数量不一致")
    return text, edges


@contextmanager
def profile_route(client, job, step, *, kind="pr", keep=(), optional=False):
    name = temporary_name(client, job, kind)
    steps = tuple(client.list_steps(job, fresh=True))
    if (step not in steps or len({s.casefold() for s in steps}) != len(steps)
            or any(not re.fullmatch(r"[\w.+-]+", s) or s in (".", "..") for s in steps)):
        raise RuntimeError("无法确认轮廓层的 Step 范围")
    before = tuple(client.list_layers(job, strict_metadata=True, fresh=True))
    if any(row.name.casefold() == name for row in before):
        raise RuntimeError(f"轮廓层 {name} 已存在，已停止")
    require_active(client, job, step)
    # 回执异常时不得进入负责删除的 finally，哪怕此时已经查到同名层。
    unavailable = False
    try:
        if optional:
            status, answer = client.com("profile_to_rout", layer=name, width=1)
            if status != "0":
                if (not isinstance(status, str) or not re.fullmatch(r"[1-9][0-9]*", status)
                        or status == "10004" or client.communication_failed
                        or tuple(client.list_layers(job, strict_metadata=True, fresh=True)) != before
                        or tuple(client.list_steps(job, fresh=True)) != steps):
                    raise RuntimeError(f"原生轮廓回执或矩阵未确认：{status} {answer}")
                unavailable = True
        else:
            client.checked_com("profile_to_rout", layer=name, width=1)
        if not unavailable:
            rows = _identity(client, job, name, before)
            initial, edges = _read(client, job, step, name, steps)
        require_active(client, job, step)
    except _ERRORS as exc:
        raise RuntimeError(f"Profile 临时层 {name} 创建或归属未确认，保留现场：{str(exc) or type(exc).__name__}") from exc
    if unavailable:
        yield "", ()
        return
    try:
        yield name, edges
    finally:
        if name not in keep:
            try:
                require_active(client, job, step)
                if (_identity(client, job, name, before) != rows
                        or _read(client, job, step, name, steps)[0] != initial
                        or tuple(client.list_layers(job, strict_metadata=True, fresh=True)) != rows
                        or tuple(client.list_steps(job, fresh=True)) != steps):
                    raise RuntimeError("轮廓内容或矩阵已变化")
                require_active(client, job, step)
                errors = client.delete_layers_quietly((name,))
                if errors:
                    raise RuntimeError("、".join(errors))
                if tuple(client.list_layers(job, strict_metadata=True, fresh=True)) != before:
                    raise RuntimeError("删除后矩阵未恢复")
            except _ERRORS as exc:
                raise RuntimeError(f"Profile 临时层 {name} 清理未确认，请核查：{str(exc) or type(exc).__name__}") from exc
