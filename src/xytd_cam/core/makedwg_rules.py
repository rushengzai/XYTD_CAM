"""单体图命名、面别和合并规则。持久配置与单次任务的覆盖值分开。"""
from __future__ import annotations

import json
import re
import tempfile
from dataclasses import asdict, fields, replace
from pathlib import Path

from xytd_cam.core.step_naming import dock_prefs_path
from xytd_cam.ui.contracts import (
    MakeDwgMaterial as Material, MakeDwgOverride as Override, MakeDwgRules as Rules,
    MakeDwgStandard as Standard, MakeDwgUnit as Unit,
)

SIDES = ("top", "bottom", "none")
RULE_FILE = "XYTD_DWG_Rules.json"


def default_rules():
    from .makedwg_layout import _LAYER_ALIASES

    def row(name, title, side="none"):
        keys = [name]
        keys.extend(k for k, v in _LAYER_ALIASES.items() if v == _LAYER_ALIASES[name] and k != name)
        return Standard(", ".join(keys), title, side)

    entries = []
    for top, bottom, label in (("gtl", "gbl", "线路"), ("ct", "cb", "开窗"), ("gts", "gbs", "阻焊"),
                               ("ly1", "ly2", "绿油"), ("gto", "gbo", "字符"), ("gtp", "gbp", "锡膏"),
                               ("ym-1", "ym-2", "电磁膜")):
        entries.extend((row(top, "正面" + label, "top"), row(bottom, "反面" + label, "bottom")))
    entries.extend((
        Standard("l2, in2, mid2, sig2, l3, in3, mid3, sig3", "内层线路", "top"),
        Standard("l4, in4, mid4, sig4, l5, in5, mid5, sig5", "内层线路", "bottom"),
    ))
    entries.extend((row("drl", "钻孔+外形"), row("gko", "外形"), row("mk", "模具外形"),
                    row("outline", "外形")))
    return Rules(tuple(entries), (Material("FR4补强", "fr4", "fr4-t", "fr4-b"),))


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
