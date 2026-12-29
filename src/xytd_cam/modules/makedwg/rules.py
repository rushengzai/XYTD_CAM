"""单体图命名、面别、合并规则和工艺分组。持久配置与单次任务的覆盖值分开。"""
from __future__ import annotations

import json
import re
import sys
import tempfile
from dataclasses import asdict, fields, replace
from pathlib import Path
from typing import Sequence, Tuple

from xytd_cam.core.step_naming import dock_prefs_path
from xytd_cam.contracts import (
    LayerMeta, MakeDwgMaterial as Material, MakeDwgOverride as Override, MakeDwgRules as Rules,
    MakeDwgStandard as Standard, MakeDwgUnit as Unit,
)

SIDES = ("top", "bottom", "none")
RULE_FILE = "XYTD_DWG_Rules.json"


def default_rules():
    """首用与恢复默认共用随套件发布的规则，独立于工作台个人配置。"""
    root = Path(sys._MEIPASS) if hasattr(sys, "_MEIPASS") else Path(__file__).resolve().parents[4]
    return read_rules(root / "assets" / RULE_FILE)


def split_names(value):
    return tuple(s.strip().casefold() for s in re.split("[,，]", value) if s.strip())


def names_of(rule):
    return split_names(rule.names) if isinstance(rule, Standard) else split_names(rule.top) + split_names(rule.bottom)


def check_text(text):
    if not isinstance(text, str) or not text.strip() or not text.isprintable():
        raise ValueError("名称不能为空或包含控制字符。")
    return text.strip()


def validate_rules(rules):
    check_text(rules.top_title)
    check_text(rules.bottom_title)
    seen = {}
    for group, rows in (("标准图层", rules.standard), ("辅料", rules.materials)):
        for i, rule in enumerate(rows, 1):
            where = f"{group}第 {i} 行"
            if type(rule.enabled) is not bool or any(
                    type(v) is not str or (v and not v.isprintable())
                    for k, v in asdict(rule).items() if k != "enabled"):
                raise ValueError(f"{where} 字段类型或字符无效。")
            if not rule.title.strip() or not names_of(rule):
                raise ValueError(f"{where} 请填写名称和至少一个层名。")
            if isinstance(rule, Standard) and rule.side not in SIDES:
                raise ValueError(f"{where} 面别无效。")
            if isinstance(rule, Material) and not rule.base.strip():
                raise ValueError(f"{where} 请填写基础名称。")
            for name in names_of(rule):
                if name in seen:
                    raise ValueError(f"层名 {name} 重复：{seen[name]}、{where}。")
                seen[name] = where
    return rules


def rules_path():
    return dock_prefs_path().with_name(RULE_FILE)


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("规则文件存在重复字段。")
    return result


def read_rules(path):
    def parse(cls, row):
        if not isinstance(row, dict) or set(row) != {f.name for f in fields(cls)}:
            raise ValueError("规则字段缺失或格式不匹配。")
        return cls(**row)

    try:
        data = json.loads(Path(path).read_text(encoding="utf-8-sig"), object_pairs_hook=_unique)
        if not isinstance(data, dict) or type(data.get("version")) is not int or data.pop("version") != 1:
            raise ValueError("规则文件版本不兼容。")
        for key, cls in (("standard", Standard), ("materials", Material)):
            if not isinstance(data.get(key), list):
                raise ValueError("规则列表格式无效。")
            data[key] = tuple(parse(cls, row) for row in data[key])
        return validate_rules(parse(Rules, data))
    except (RecursionError, TypeError, UnicodeError) as exc:
        raise ValueError("无法解析规则文件。") from exc


def load_rules():
    try:
        return read_rules(rules_path())
    except FileNotFoundError:
        return default_rules()


def write_rules(path, rules):
    data = dict(version=1, **asdict(validate_rules(rules)))
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    stream = tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False)
    pending = Path(stream.name)
    try:
        with stream:
            json.dump(data, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
        pending.replace(path)
    finally:
        pending.unlink(missing_ok=True)


def save_rules(rules):
    validate_rules(rules)
    path = rules_path()
    if path.exists():
        try:
            old = read_rules(path)
        except ValueError:
            # 损坏的配置不可覆盖上一份有效备份。
            old = None
        if old == rules:
            return
        if old:
            write_rules(path.with_suffix(".bak.json"), old)
    write_rules(path, rules)


def compare_rules(current, incoming):
    """按完整层名匹配，跨种类或一对多视为冲突。"""
    rows = current.standard + current.materials
    for new in incoming.standard + incoming.materials:
        keys = set(names_of(new))
        hits = tuple(old for old in rows if keys.intersection(names_of(old)))
        if not hits:
            status = "新增"
        elif new in hits:
            status = "相同"
        elif len(hits) == 1 and type(hits[0]) is type(new) and set(names_of(hits[0])) == keys:
            status = "修改"
        else:
            status = "冲突"
        yield status, new, hits


def merge_rules(current, incoming, chosen, *, use_titles=False):
    rows = list(current.standard + current.materials)
    for _, rule, hits in compare_rules(current, incoming):
        if rule not in chosen:
            continue
        index = min((rows.index(old) for old in hits if old in rows), default=len(rows))
        rows = [row for row in rows if row not in hits]
        rows.insert(index, rule)
    titles = incoming if use_titles else current
    return validate_rules(replace(titles, standard=tuple(r for r in rows if isinstance(r, Standard)),
                                  materials=tuple(r for r in rows if isinstance(r, Material))))


def suggest_materials(names, sides=None):
    groups = {}
    for name in names:
        match = re.fullmatch(r"(.+)[-_]([tb])", name, re.I)
        base = match[1] if match else name
        group = groups.setdefault(base.casefold(), Material(base, base, "", ""))
        side = (sides or {}).get(name)
        if not side and match:
            side = "top" if match[2].lower() == "t" else "bottom"
        if side in ("top", "bottom"):
            group = replace(group, **{side: ", ".join(filter(None, (getattr(group, side), name)))})
        groups[base.casefold()] = group
    return tuple(groups.values())


def resolve_units(layers, rules, overrides=()):
    """只处理已选层。规则内同名别名仍逐层独立，辅料按面在末尾成组。"""
    validate_rules(rules)
    edits = {item.key: item for item in overrides}
    standards = {key: (i, r) for i, r in enumerate(rules.standard) if r.enabled for key in names_of(r)}
    materials = {key: s for r in rules.materials if r.enabled for s in SIDES[:2]
                 for key in split_names(getattr(r, s))}
    singles = []
    grouped = {"top": [], "bottom": []}
    unknown = set()
    for layer in layers:
        name = layer.name
        key = name.casefold()
        edit = edits.get(name, Override(name))
        rank, rule = standards.get(key, (len(rules.standard), None))
        material = key in materials
        side = rule.side if rule else materials.get(key, layer.side.strip().lower())
        title = rule.title if rule else name
        if not rule and not material:
            unknown.add(name)
        if edit.side:
            side = edit.side
        if side not in SIDES:
            side = "none"
        if edit.kind:
            material = edit.kind == "material"
        if material:
            if side not in grouped:
                raise ValueError(f"辅料 {name} 需要指定正反面。")
            grouped[side].append(name)
            continue
        if rule and side != rule.side and side != "none" and title.startswith(("正面", "反面")):
            title = ("正面" if side == "top" else "反面") + title[2:]
        singles.append((rank, Unit((name,), check_text(edit.title or title), side,
                                   unknown=(name,) if name in unknown else ())))
    units = [u for _, u in sorted(singles, key=lambda item: item[0])]
    for side, members in grouped.items():
        if members:
            edit = edits.get("@" + side, Override(""))
            title = edit.title or getattr(rules, side + "_title")
            units.append(Unit(tuple(members), check_text(title), side, True,
                              tuple(n for n in members if n in unknown)))
    return tuple(units)


_Groups = Tuple[Tuple[str, str, Tuple[LayerMeta, ...]], ...]
_Plan = Tuple[Tuple[LayerMeta, float, float], ...]

MAX_COLS_PER_GROUP_ROW = 4
GAP_MM = 20.0
GROUP_GAP_MM = 40.0

# 贴片图固定四层与两组合并规则：顶层 GW-GTP+GW-GTO 为一组，底层 GW-GBP+GW-GBO 为一组。
SMT_FIXED_LAYERS: Tuple[str, ...] = ("gw-gtp", "gw-gto", "gw-gbp", "gw-gbo")
SMT_MERGE_PAIRS: Tuple[Tuple[str, ...], ...] = (
    ("gw-gtp", "gw-gto"),
    ("gw-gbp", "gw-gbo"),
)
# 贴片图按工艺分两层：丝印（GTO/GBO）与锡膏（GTP/GBP）。
SMT_PROCESS_LAYERS: Tuple[Tuple[str, str, Tuple[str, ...]], ...] = (
    ("silk", "丝印", ("gw-gto", "gw-gbo")),
    ("paste", "锡膏", ("gw-gtp", "gw-gbp")),
)
SMT_PROCESS_KEYS: Tuple[str, ...] = tuple(key for key, _, _ in SMT_PROCESS_LAYERS)
_SMT_PROCESS_BY_NAME = {
    name: key for key, _, members in SMT_PROCESS_LAYERS for name in members
}
_SMT_BOTTOM_LAYERS = frozenset(("gw-gbp", "gw-gbo"))


def filter_smt_layers(layers: Sequence[LayerMeta]) -> Tuple[LayerMeta, ...]:
    """按固定四层顺序筛选贴片图源层（大小写不敏感）。"""
    by_key = {}
    for layer in layers:
        key = layer.name.strip().lower()
        if key not in by_key:
            by_key[key] = layer
    return tuple(by_key[key] for key in SMT_FIXED_LAYERS if key in by_key)


def smt_cell_groups(names: Sequence[str]) -> Tuple[Tuple[str, Tuple[str, ...]], ...]:
    """按贴片图两组合并口径分组，返回 (代表层名, 成员层名元组)。"""
    lowered = {}
    for name in names:
        key = name.strip().lower()
        if key not in lowered:
            lowered[key] = name
    groups = []
    for pair in SMT_MERGE_PAIRS:
        members = tuple(lowered[key] for key in pair if key in lowered)
        if members:
            groups.append((members[0], members))
    used = {name for _, members in groups for name in members}
    for name in names:
        if name not in used:
            groups.append((name, (name,)))
    return tuple(groups)


def is_smt_group_mirrored(members: Sequence[LayerMeta]) -> bool:
    """组内任一层为底层（side=bottom 或属于 GW-GBP/GW-GBO）则整组镜像。"""
    return any(
        member.side.strip().lower() == "bottom" or member.name.strip().lower() in _SMT_BOTTOM_LAYERS
        for member in members
    )


def smt_output_layers(step: str) -> Tuple[str, ...]:
    """贴片图按工艺生成的独立输出层：丝印层与锡膏层。"""
    return tuple(f"{step}-smt-{key}" for key in SMT_PROCESS_KEYS)


def protected_drawing_layers(step: str) -> Tuple[str, ...]:
    """返回单体图与贴片图的全部受保护画布与参考框层名。"""
    return (
        f"{step}-dwg", f"{step}-dwg-frame",
        f"{step}-smt", f"{step}-smt-frame",
        *smt_output_layers(step),
    )


def smt_process_key(name: str) -> str:
    """返回固定源层所属的贴片图工艺层键（silk/paste）。"""
    key = _SMT_PROCESS_BY_NAME.get(name.strip().lower())
    if key is None:
        raise ValueError(f"非贴片图固定源层，无法归属丝印/锡膏工艺层：{name}")
    return key


def smt_process_members(members) -> Tuple[Tuple[str, Tuple[LayerMeta, ...]], ...]:
    """按丝印/锡膏工艺拆分单元内成员，保持工艺顺序。"""
    buckets = {key: [] for key in SMT_PROCESS_KEYS}
    for member in members:
        buckets[smt_process_key(member.name)].append(member)
    return tuple((key, tuple(buckets[key])) for key in SMT_PROCESS_KEYS)


def smt_group_title(members: Sequence[LayerMeta]) -> str:
    return "底层贴片" if is_smt_group_mirrored(members) else "顶层贴片"


def smt_group_label(members: Sequence[str]) -> str:
    return " + ".join(members)

MAKEDWG_LAYER_GROUPS: Tuple[Tuple[str, str], ...] = (
    ("signal", "线路层"),
    ("solder_mask_cover", "阻焊（覆盖膜）"),
    ("solder_mask_ink", "阻焊油墨"),
    ("green_oil", "绿油"),
    ("silk_screen", "丝印"),
    ("solder_paste", "锡膏"),
    ("emi", "电磁膜"),
    ("drill", "钻孔"),
    ("rout", "外形 / 成型"),
    ("other", "其他 / 辅料"),
)


def _classify(group_index: int, rank: Tuple[int, int]) -> Tuple[int, str, str, Tuple[int, int]]:
    group_id, group_title = MAKEDWG_LAYER_GROUPS[group_index]
    return group_index, group_id, group_title, rank


_LAYER_ALIASES = {
    name: _classify(group, rank)
    for aliases, group, rank in (
        ('ct', 1, (0, 0)),
        ('cb', 1, (2, 0)),
        ('ly1 ly-1 ly_1', 3, (0, 1)),
        ('ly2 ly-2 ly_2', 3, (2, 2)),
        ('ym-1 ym1 ym_1', 6, (0, 1)),
        ('ym-2 ym2 ym_2', 6, (2, 2)),
        ('gtl t top l1 g1 comp component', 0, (0, 0)),
        ('gbl b bot bottom sold solder', 0, (2, 0)),
        ('gts tsm sm-t sm_t mask-t mask_t solder_mask_top', 2, (0, 0)),
        ('gbs bsm sm-b sm_b mask-b mask_b solder_mask_bottom', 2, (2, 0)),
        ('gto to sst ss-t ss_t silk-t silk_t gw-gto', 4, (0, 0)),
        ('gbo bo ssb ss-b ss_b silk-b silk_b gw-gbo', 4, (2, 0)),
        ('gtp tp spt sp-t sp_t paste-t paste_t gw-gtp', 5, (0, 0)),
        ('gbp bp spb sp-b sp_b paste-b paste_b gw-gbp', 5, (2, 0)),
        ('drl drill pth npth slot via', 7, (1, 0)),
        ('gko', 8, (1, 0)),
        ('mk', 8, (1, 1)),
        ('ko outline rout profile mill vcut', 8, (1, 2)),
    )
    for name in aliases.split()
}


def classify_makedwg_layer(layer: LayerMeta) -> Tuple[int, str, str, Tuple[int, int]]:
    name = layer.name.strip().lower()
    if name in _LAYER_ALIASES:
        return _LAYER_ALIASES[name]
    for pattern, group, offset, minimum, maximum in (
        (r"[lg](\d+)", 0, 0, 2, None),
        (r"(?:in|inner|mid|sig)[-_]?(\d+)", 0, 0, 0, None),
        (r"(\d+)", 0, 0, 2, 99),
        (r"(?:vcc|gnd|pwr|plane)[-_]?(\d*)", 0, 10000, 0, None),
        (r"(?:f|(?:drl|drill)[-_]?)(\d+)", 7, 0, 0, None),
        (r"gm(\d+)", 8, 10, 0, None),
    ):
        match = re.fullmatch(pattern, name)
        if match:
            number = int(match[1] or 0)
            if minimum <= number and (maximum is None or number <= maximum):
                return _classify(group, (1, offset + number))
    # 未命中明确常规工艺命名，一律归入第 10 组「其他 / 辅料」，保持原 Matrix 相对顺序
    return _classify(9, (1, 0))
