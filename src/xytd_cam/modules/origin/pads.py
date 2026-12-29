"""原稿 PAD 试转、图元变化核对、批量处理和临时层清理。"""
from __future__ import annotations

import hashlib
import logging
import math
import re
from collections import Counter, defaultdict
from dataclasses import replace
from decimal import Decimal

from xytd_cam.contracts import OriginResult
from .common import (
    fingerprint, layer_snapshot as _layer_snapshot, require_active, temporary_name, validate_origin,
)


_SIZE = r"\d+(?:\.\d+)?"
_ROUND = re.compile(rf"[rs]({_SIZE})")
_RECT = re.compile(rf"(?:rect|oval)({_SIZE})x({_SIZE})(?:xr{_SIZE})?")


def _radius(symbol, has_mask):
    single = _ROUND.fullmatch(symbol)
    pair = _RECT.fullmatch(symbol)
    if single:
        width = height = float(single[1])
    elif pair:
        width, height = map(float, pair.groups())
    else:
        raise ValueError(f"无法核对新增符号 {symbol}")
    small, large = sorted((width, height))
    if small < 100 or large > 5000 or large > small * (5 if has_mask else 3):
        raise ValueError(f"疑似长条或尺寸异常的焊盘 {symbol}")
    # 符号尺寸为微米，使用外接圆覆盖旋转焊盘。铜面仍须独立比较。
    return math.hypot(width, height) / 2000 + 0.0001


def _plain(signature):
    if any(len(row) > 1 and row[1].partition(";")[2].strip() for row in signature):
        raise ValueError("变化图元含附加属性")
    kind, *tail = signature[0]
    fields = tail[0].partition(";")[0].split() if tail else []
    index = 0 if kind == "S" else 1
    if len(fields) <= index or fields[index] != "P":
        raise ValueError("变化图元为负片或极性未知")
    return fields


def analyze_pads(before, after, has_mask):
    """每个新 PAD 都要能关联到消失的绘制图元，不接受一根直线直接变 PAD。"""
    old, new = Counter(before.geometry), Counter(after.geometry)
    added, removed = new - old, old - new
    cells = defaultdict(list)
    pads = []
    for signature, coords in added.elements():
        if signature[0][0] != "P":
            raise ValueError("出现新增或改动的非 PAD 图元")
        fields = _plain(signature)
        x, y = coords
        radius = _radius(fields[0], has_mask)
        cells[math.floor(x), math.floor(y)].append(len(pads))
        pads.append((x, y, radius))
    if not pads:
        raise ValueError("图形发生变化但没有新增 PAD")

    groups = [[] for _ in pads]
    for signature, coords in removed.elements():
        kind = signature[0][0]
        if kind not in ("L", "A", "S"):
            raise ValueError("已有 PAD、文字或其他受保护图元被修改")
        _plain(signature)
        points = list(zip(coords[::2], coords[1::2]))
        if kind == "A":
            points = points[:2]
        u, v = map(math.floor, points[0])
        candidates = []
        for i in range(u-4, u+5):
            for j in range(v-4, v+5):
                for index in cells.get((i, j), ()):
                    x, y, radius = pads[index]
                    if all(math.hypot(a-x, b-y) <= radius for a, b in points):
                        candidates.append(index)
        if len(candidates) != 1:
            raise ValueError("被替换的图元无法唯一对应新增 PAD")
        groups[candidates[0]].append(kind)
    for (x, y, _), group in zip(pads, groups):
        if not group or group == ["L"]:
            raise ValueError(f"疑似走线或缺少对应图形（{x:.4f}, {y:.4f} mm）")
    return len(pads)


class PadTemporaryLayers:
    def __init__(self, client, context, notes):
        self.client = client
        self.job, self.step = context.job, context.step
        self.steps = tuple(context.steps)
        self.notes = notes
        self.names = []
        self.owned = {}

    def _matrix(self):
        return self.client.list_layers(self.job, strict_metadata=True, fresh=True)

    def _steps(self):
        steps = self.client.list_steps(self.job, fresh=True)
        if (tuple(steps) != self.steps or self.step not in steps
                or len({step.casefold() for step in steps}) != len(steps)
                or any(not re.fullmatch(r"[\w.+-]+", step) or step in (".", "..") for step in steps)):
            raise RuntimeError("无法确认 PAD 临时层的完整 Step 范围。")

    def before(self, name):
        self._steps()
        require_active(self.client, self.job, self.step)
        rows = self._matrix()
        if any(row.name.casefold() == name.casefold() for row in rows):
            raise RuntimeError(f"临时层名 {name} 已占用，保留并停止。")
        return rows

    def _content(self, name):
        path = f"-t layer -e {self.job}/{self.step}/{name} -d "
        text = self.client.do_info_text(path + "FEATURES", units="mm")
        header = text.strip().split("\n", 1)[0].strip()
        if not header or (header.startswith("###") and header != f"### Layer - {name} features data ###"):
            raise RuntimeError(f"{name} 图元报告为空或层名不匹配。")
        count = self.client.do_info(path + "FEAT_HIST", units="mm").get("gFEAT_HISTtotal")
        actual = sum(bool(re.match(r"^(?:#\d+\s+)?#?(?:P|L|A|T|B|S)\b", line.strip()))
                     for line in text.splitlines())
        if count != str(actual):
            raise RuntimeError(f"{name} 图元总数与回读不符。")
        return text, hashlib.sha256(text.encode("utf-8")).digest()

    def _identity(self, name, rows):
        layer = next((row for row in rows if row.name == name), None)
        if (not layer or layer.context != "misc" or layer.layer_type not in ("signal", "document")
                or layer.side != "none"):
            raise RuntimeError(f"{name} 非预期临时层属性。")
        data = self.client.do_info(f"-t matrix -e {self.job}/matrix -d ROW -p name+polarity", units="mm")
        names, signs = data.get("gROWname"), data.get("gROWpolarity")
        if (not isinstance(names, list) or not isinstance(signs, list) or len(names) != len(signs)
                or [n for n in names if n] != [row.name for row in rows] or signs[names.index(name)] != "positive"):
            raise RuntimeError(f"无法核实 {name} 的正片属性。")
        return layer

    def created(self, name, before, *, optional=False, empty=False):
        """仅在创建命令成功后调用。比较命令和 DFM 可不生成附加层。"""
        rows = self._matrix()
        if optional and rows == before:
            return None
        if tuple(row for row in rows if row.name != name) != before:
            raise RuntimeError(f"{name} 创建前后矩阵有其他变化，停止处理。")
        layer = self._identity(name, rows)
        text, digest = self._content(name)
        if empty and (layer.layer_type != "signal" or text.strip() != f"### Layer - {name} features data ###"):
            raise RuntimeError(f"新建试转层 {name} 非空或属性异常，停止试转。")
        self.owned[name] = (layer, digest)
        return text

    def verify(self, original):
        self._steps()
        for name in self.owned:
            self.check(name)
        rows = self._matrix()
        if (tuple(row for row in rows if row.name not in self.owned) != original
                or any(layer not in rows for layer, _ in self.owned.values())):
            raise RuntimeError("试转期间矩阵发生变化，已停止。")

    def check(self, name, *, updated=False):
        layer, digest = self.owned[name]
        current = self._identity(name, self._matrix())
        text, actual = self._content(name)
        if layer != current or (not updated and actual != digest):
            raise RuntimeError(f"{name} 属性或内容变化。")
        if updated:
            self.owned[name] = (layer, actual)
        return text

    def _verify_other_steps(self, name):
        self._steps()
        for step in self.steps:
            if step == self.step:
                continue
            path = f"-t layer -e {self.job}/{step}/{name} -d "
            hist = self.client.do_info(path + "FEAT_HIST", units="mm")
            if (hist.get("gFEAT_HISTtotal") != "0"
                    or self.client.do_info_text(path + "FEATURES", units="mm").strip()
                    != f"### Layer - {name} features data ###"):
                raise RuntimeError(f"无法确认 {step}/{name} 为空。")

    def cleanup(self):
        for name in self.names:
            try:
                require_active(self.client, self.job, self.step)
                rows = self._matrix()
                matches = [row for row in rows if row.name.casefold() == name.casefold()]
                if not matches:
                    continue
                if name not in self.owned or matches != [self.owned[name][0]]:
                    raise ValueError("未确认本次创建或图层属性变化")
                for _ in range(2):
                    self._verify_other_steps(name)
                    self.check(name)
                self._steps()
                require_active(self.client, self.job, self.step)
                if self._matrix() != rows:
                    raise ValueError("清理期间矩阵变化")
            except (ValueError, RuntimeError, OSError, EOFError) as exc:
                self.notes.append(f"保留临时层 {name}，清理未确认：{str(exc) or type(exc).__name__}")
                if self.client.communication_failed or isinstance(exc, (OSError, EOFError)):
                    return
                continue
            try:
                self.client.checked_com("delete_layer", layer=name)
                after = self._matrix()
                if any(row.name.casefold() == name.casefold() for row in after):
                    raise RuntimeError("删除后仍有同名层")
                if after != tuple(row for row in rows if row.name != name):
                    self.notes.append(f"删除 {name} 后矩阵另有变化，逐层复核其余临时层。")
                    for key, (layer, _) in tuple(self.owned.items()):
                        if layer not in after:
                            self.owned.pop(key)
            except (ValueError, RuntimeError, OSError, EOFError) as exc:
                self.notes.append(f"临时层 {name} 删除未确认，不重试：{str(exc) or type(exc).__name__}")
                return


logger = logging.getLogger("xytd_cam.modules.origin.operations")
_CHECKLIST = "valor_cleanup_auto_subst"
_ERRORS = (RuntimeError, ValueError, OSError, EOFError)
_CELL = Decimal("5.08")  # compare_layers 的 200 mil 差异格，FEATURES 以 mm 回读。
_INVALID_MAP = "铜面差异定位图层格式不完整或不匹配，禁止写回。"


def _records(text, layer=""):
    # 仅去掉已知表头。不能过滤掉未知行，否则损坏的定位图可能被读成零差异。
    rows = tuple(s for s in map(str.strip, text.splitlines()) if s)
    if rows and re.fullmatch(r"### Layer - \S+ features data ###", rows[0]):
        if layer and rows[0] != f"### Layer - {layer} features data ###":
            raise ValueError(_INVALID_MAP)
        return rows[1:]
    if layer and any(row.startswith("#L") for row in rows):
        raise ValueError(_INVALID_MAP)
    return rows


def _xy(fields):
    if len(fields) != 2 or any(not re.fullmatch(r"-?[0-9]{1,9}(?:\.[0-9]{1,9})?", v) for v in fields):
        raise ValueError(_INVALID_MAP)
    return Decimal(fields[0]), Decimal(fields[1])


def _check_frame(rows, x, y):
    # E105 的 r0 中心后紧跟左、上、右、下四边，共用边也必须各自闭合。
    half = _CELL / 2
    corners = ((x - half, y - half), (x - half, y + half), (x + half, y + half), (x + half, y - half))
    if len(rows) != 4:
        raise ValueError(_INVALID_MAP)
    for row, start, end in zip(rows, corners, corners[1:] + corners[:1]):
        if (row[0] != "#L" or row[5:] != ["r0", "P", "0"]
                or _xy(row[1:3]) != start or _xy(row[3:5]) != end):
            raise ValueError(_INVALID_MAP)


def _positions(records):
    rows = [record.split() for record in records]
    if not rows or not all(rows):
        raise ValueError(_INVALID_MAP)
    points = []
    centers = set()
    grid = any(row[0] == "#L" for row in rows)
    index = 0
    while index < len(rows):
        row = rows[index]
        index += 1
        x, y = _xy(row[1:3])
        if (x, y) in centers:
            raise ValueError(_INVALID_MAP)
        centers.add((x, y))
        if row[0] == "#L" and row[5:] == ["s5080", "P", "0"] and _xy(row[3:5]) == (x, y):
            continue  # 零长方形线仅标记无差异的网格。
        if row[0] != "#P":
            raise ValueError(_INVALID_MAP)
        if grid:
            if row[3:] != ["r0", "P", "0", "0", "N"]:
                raise ValueError(_INVALID_MAP)
            _check_frame(rows[index:index + 4], x, y)
            index += 4
        elif (row[4:] not in (["P", "0"], ["P", "0", "0", "N"])
              or not re.fullmatch(r"r[1-9][0-9]*(?:\.[0-9]+)?", row[3])):
            raise ValueError(_INVALID_MAP)
        points.append((float(x), float(y)))
    if grid:
        xs = sorted({x for x, _ in centers})
        ys = sorted({y for _, y in centers})
        for axis in (xs, ys):
            if any(b - a != _CELL for a, b in zip(axis, axis[1:])):
                raise ValueError(_INVALID_MAP)
        if len(xs) * len(ys) != len(centers):
            raise ValueError(_INVALID_MAP)
    return tuple(points)


def _check_token(request, token):
    if not request.token or request.token != token:
        raise ValueError("数据已变化，请刷新并重新确认。")


class _PadBatch:
    """每轮重新试转，预览和定位结束即清理。只改写原层内图元，矩阵行保持不动。"""

    def __init__(self, client, context, notes):
        self.client = client
        self.context = context
        self.notes = notes
        self.temp = PadTemporaryLayers(client, context, notes)
        self.temporary = self.temp.names
        self.markers = []
        self.grid_maps = {}
        self.staged = {}
        self.backup = {}
        self.original = {}

    def _new(self, kind):
        self.check_active()
        name = temporary_name(self.client, self.context.job, kind)
        if kind == "pd":
            derived = name + "+++"
            if any(item.name.casefold() == derived.casefold() for item in self.client.list_layers(self.context.job)):
                raise RuntimeError("临时层的派生名称已存在，请重试。")
            self.temporary.append(derived)
        self.temporary.append(name)
        return name

    def check_active(self):
        require_active(self.client, self.context.job, self.context.step)

    def cleanup(self):
        self.temp.cleanup()

    def _read(self, layer):
        path = f"{self.context.job}/{self.context.step}/{layer}"
        text = self.client.do_info_text(f"-t layer -e {path} -d FEATURES", units="mm")
        return _layer_snapshot(text, layer)

    def _copy(self, source, target):
        self.check_active()
        with self.client.isolated_layer_scope(source, work_layer=source, restore_state=False, errors=self.notes):
            self._confirm_layer(source)
            creating = target in self.backup.values()
            if creating:
                before = self.temp.before(target)
            elif target in self.temp.owned:
                self.temp.check(target)
            self.client.checked_com("sel_copy_other", dest="layer_name", target_layer=target, invert="no", size=0)
            if creating:
                self.temp.created(target, before)
            elif target in self.temp.owned:
                self.temp.check(target, updated=True)
        if not self._read(source).matches(self._read(target), f"{source} → {target}"):
            raise RuntimeError(f"{source} → {target} 图元复核不一致。")

    def _confirm_layer(self, layer):
        if (self.client.checked_com("get_work_layer").strip() != layer
                or self.client.checked_com("get_affect_layer").split() != [layer]):
            raise RuntimeError(f"工作层或影响层与 {layer} 不一致，已停止。")
        self.check_active()

    def _replace(self, source, target, *, expected, touched=None):
        self.check_active()
        incoming = self._read(source)
        if not incoming.count:
            raise RuntimeError(f"{source} 无有效图元，禁止写回。")
        if touched is not None:
            if (incoming.digest() != expected.digest() or self.notes or
                    not self.original[target].matches(self._read(self.backup[target]), f"{target} 写前备份")):
                raise RuntimeError(f"{target} 试转图形或备份已变化，已停止。")
        current = self._read(target)
        if touched is None and current.count and current.digest() != expected.digest():
            raise RuntimeError(f"{target} 含未确认的图元，保留现场。")
        if current.count:
            with self.client.isolated_layer_scope(target, work_layer=target, restore_state=False, errors=self.notes):
                before = self._read(target).digest()
                if before != current.digest() or (touched is not None and before != self.original[target].digest()):
                    raise RuntimeError(f"{target} 在写回前已变化，已停止。")
                self._confirm_layer(target)
                if touched is not None:
                    touched.append(target)
                self.client.checked_com("sel_delete")
            if self._read(target).count:
                raise RuntimeError(f"{target} 清空未确认。")
        elif touched is not None:
            raise RuntimeError(f"{target} 在写回前已清空，已停止。")
        self._copy(source, target)

    def _mask(self, name):
        layers = self.context.layers
        side = next(item.side for item in layers if item.name == name)
        if side not in ("top", "bottom"):
            return ""
        candidates = [item.name for item in layers if item.side == side and item.context == "board"
                      and item.layer_type == "solder_mask" and not item.name.endswith("+++")
                      and re.fullmatch(r"[A-Za-z0-9_.+-]+", item.name)]
        preferred = ("gts", "ct") if side == "top" else ("gbs", "cb")
        return next((item for key in preferred for item in candidates if item.lower() == key), "")

    def _construct(self, layer, mask):
        self.check_active()
        # metric_units 下 E105 的物理尺寸参数以微米给出。
        params = (f"((pp_layer={layer})(pp_in_selected=All)(pp_min_smd=100)(pp_max_smd=5000)"
                  f"(pp_tol=12.7)(pp_ref_sm={mask})(pp_auto_ref=.None)"
                  "(pp_work=Features)(pp_construct=No))")
        com = self.client.checked_com
        with self.client.isolated_layer_scope(layer, work_layer=layer, restore_state=False, errors=self.notes):
            com("chklist_single", action=_CHECKLIST, show="no")
            try:
                com("chklist_cupd", chklist=_CHECKLIST, nact="1", params=params, mode="regular")
                self._confirm_layer(layer)
                self.temp.check(layer)
                before = self.temp.before(layer + "+++")
                com("chklist_run", chklist=_CHECKLIST, nact="1", area="global")
                self.temp.created(layer + "+++", before, optional=True)
                self.temp.check(layer, updated=True)
            finally:
                com("chklist_close", chklist=_CHECKLIST, mode="hide")

    def _compare(self, name, stage):
        diff = self._new("df")
        self.check_active()
        # E105 的比较容差和差异图分辨率均以 mil 指定。
        with self.client.working_units("inch", self.notes, guard=self.check_active):
            before = self.temp.before(diff)
            answer = self.client.checked_com(
                "compare_layers", layer1=name, job2=self.context.job, step2=self.context.step, layer2=stage,
                layer2_ext="", tol=0.03, area="global", consider_sr="yes", ignore_attr="",
                map_layer=diff, map_layer_res=200,
            ).strip()
            text = self.temp.created(diff, before, optional=True)
        if not answer.isascii() or not answer.isdecimal():
            raise RuntimeError(f"{name} 未取得有效铜面差异数量，禁止写回。")
        count = int(answer)
        points = ()
        grid_digest = None
        if text is not None:
            records = _records(text, diff)
            points = _positions(records)
            if any(row.startswith("#L") for row in records):
                grid_digest = fingerprint(records)
        if count != len(points):
            raise RuntimeError(f"{name} 铜面差异结果与定位图层不符，禁止写回。")
        if not count and stage == self.backup.get(name) and self.grid_maps.get(name) != grid_digest:
            raise RuntimeError(f"{name} 写回后铜面复核网格与试转不符")
        if grid_digest:
            self.grid_maps[name] = grid_digest
        self.markers.extend((name, point) for point in points)
        return count

    def process(self, request, mode):
        total = 0
        changes = []
        counts = []
        matrix = self.client.do_info(f"-t matrix -e {request.job}/matrix -d ROW -p name+polarity", units="mm")
        names, signs = matrix.get("gROWname"), matrix.get("gROWpolarity")
        if not isinstance(names, list) or not isinstance(signs, list) or len(names) != len(signs):
            raise RuntimeError("无法确认线路层极性，未执行转换。")
        polarity = dict(zip(names, signs))
        for layer in request.layers:
            if polarity.get(layer, "").lower() != "positive":
                raise RuntimeError(f"{layer} 非正片或极性未知，禁止转换。")
            records = self._read(layer)
            if not records.count:
                raise RuntimeError(f"{layer} 没有可转换图元，请取消勾选该层。")
            self.original[layer] = records
        version = fingerprint(request.job, request.step, request.layers, self.context.layers,
                              [(k, v.digest()) for k, v in self.original.items()])
        if mode != "preview" and not request.token.startswith(version + "."):
            raise ValueError("原图形或图层已变化，请重新检查。")
        for layer, records in self.original.items():
            stage = self._new("pd")
            before = self.temp.before(stage)
            self.client.checked_com("create_layer", ins_layer="", layer=stage, context="misc",
                                    polarity="positive", type="signal")
            self.temp.created(stage, before, empty=True)
            self._copy(layer, stage)
            mask = self._mask(layer)
            self._construct(stage, mask)
            output = _layer_snapshot(self.temp.check(stage), stage)
            if not output.count:
                raise RuntimeError(f"{layer} 试转后未读到图元，禁止写回。")
            if not records.matches(output):
                try:
                    added = analyze_pads(records, output, bool(mask))
                except ValueError as exc:
                    raise RuntimeError(f"{layer}：{exc}，禁止写回。") from exc
                counts.append((layer, added))
                logger.info("自动构建 PAD %s/%s/%s 参考层=%s 新增=%d", request.job, request.step,
                            layer, mask or "无", added)
                self.staged[layer] = stage
                changes.append((layer, output))
                total += self._compare(layer, stage)
        token = version + "." + fingerprint([(k, v.digest()) for k, v in changes], self.markers, total, self.grid_maps)
        if mode != "preview":
            _check_token(request, token)
        issues = tuple(f"{layer} ({x:.4f}, {y:.4f}) mm" for layer, (x, y) in self.markers)
        added = sum(n for _, n in counts)
        summary = "、".join(f"{layer} 新增 {n} 个" for layer, n in counts)
        message = f"{summary}，铜面差异 {total} 处。" if changes else "未识别到可转换的焊盘，未写回。"
        if total:
            message += "请定位检查，差异清零后才能写回。"
        result = OriginResult(True, message, token=token,
                              issues=issues, points=tuple(p for _, p in self.markers), count=total, added_pads=added)
        if mode == "locate":
            if not 0 <= request.index < len(issues):
                raise ValueError("差异位置无效。")
            return replace(result, message=issues[request.index])
        if mode == "run" and (total or not added):
            return replace(result, ok=False)
        if mode == "preview" or not changes:
            return result
        self._commit(request, dict(changes))
        return OriginResult(True, f"已写回 {len(changes)} 层，新增 {added} 个 PAD，铜面差异 0 处。",
                            added_pads=added)

    def _commit(self, request, expected):
        for layer in self.staged:
            self.backup[layer] = self._new("bk")
            self._copy(layer, self.backup[layer])
        current = validate_origin(self.client, request)
        if self.notes or tuple(l for l in current.layers if l.name not in self.temp.owned) != self.context.layers:
            raise ValueError("试转时环境变化，请刷新后重试。")
        if any(self._read(name).digest() != original.digest() for name, original in self.original.items()) or any(
            self._read(self.staged[name]).digest() != staged.digest() or
            not self.original[name].matches(self._read(self.backup[name]), f"{name} 备份")
            for name, staged in expected.items()
        ):
            raise ValueError("原图形、试转或备份图形已变化，未写回。")
        touched = []
        verified = {}
        try:
            for layer, stage in self.staged.items():
                self.check_active()
                self.temp.verify(self.context.layers)
                self._replace(stage, layer, touched=touched, expected=expected[layer])
                actual = self._read(layer)
                if self.notes or not expected[layer].matches(actual, f"{layer} 写回"):
                    raise RuntimeError("写回图形与预览不一致或编辑器状态异常。")
                verified[layer] = actual.digest()
                if self._compare(layer, self.backup[layer]):
                    raise RuntimeError(f"{layer} 写回后铜面与备份不一致。")
            if any(self._read(name).digest() != digest for name, digest in verified.items()):
                raise RuntimeError("写回期间已复核的图形再次变化。")
        except _ERRORS as exc:
            failed = []
            for name in reversed(touched):
                backup = self.backup[name]
                try:
                    self.check_active()
                    current = self._read(name)
                    if current.digest() == self.original[name].digest():
                        continue
                    if name in verified and current.digest() != verified[name]:
                        raise RuntimeError("写回后图形又被修改，请人工核查。")
                    if not self.original[name].matches(self._read(backup), f"{name} 恢复备份"):
                        raise RuntimeError("恢复备份已变化。")
                    # 已复核写回的层可含 Genesis 的坐标舍入，按当时实读值做回滚保护。
                    self._replace(backup, name, expected=current if name in verified else expected[name])
                    if not self.original[name].matches(self._read(name), f"{name} 恢复"):
                        raise RuntimeError("恢复后图元不一致。")
                except _ERRORS as err:
                    self.temporary.remove(backup)
                    failed.append(f"{name} 恢复失败，保留 {backup}：{err}")
            status = "、".join(failed) if failed else ("已恢复并复核原始图元。" if touched else "未写回。")
            raise RuntimeError(f"写回失败：{exc}。{status}") from exc
