"""高保真铜皮/DFM 仿真客户端：真实运行 isolated_layer_scope、选区清空与多影响层联动。"""

from __future__ import annotations

import json
import re
import zlib
from collections import Counter
from copy import deepcopy
from typing import Callable, Dict, List, Optional, Sequence, Set, Tuple

from xytd_cam.core.genesis_client import GenesisClient, GenesisCommunicationError, Info
from xytd_cam.ui.contracts import LayerMeta


class CopperGenesisFake(GenesisClient):
    """继承真实 GenesisClient，完整执行 command_scope / metric_units / isolated_layer_scope。

    - 维护每层图元和 selected 状态，`sel_clear_feat` 清空受影响层选区；
    - 所有 `sel_*` 命令均作用于当前全部 `affected_layers`（为空时取 `work_layer`）；
    - 在选区为 0 时调用 `sel_delete` / `sel_move_other` 会按 Genesis 真实语义作用于整层并记录违规；
    - 跟踪检查表开关状态，验证 `chklist_close` 必调用无泄漏。
    """

    def __init__(
        self,
        *,
        job: str = "JobX",
        step: str = "edit",
        steps: Sequence[str] = ("orig", "edit", "set", "pnl"),
        layers: Optional[Sequence[LayerMeta]] = None,
        features: Optional[Dict[str, List[Dict[str, object]]]] = None,
        units: str = "inch",
        work_layer: str = "gtl",
        displayed: Optional[Sequence[str]] = None,
        affected: Optional[Sequence[str]] = None,
        dfm_creates_plus_layers: bool = False,
        fill_to_outline_creates_features: bool = True,
        fill_leaves_original_selected: bool = True,
    ) -> None:
        self._transport = None  # type: ignore[assignment]
        self._log_dirs = ()
        self._log_dir = None
        self.active_job, self.active_step = job, step
        self.steps = tuple(steps)
        self.other_step_counts: Dict[Tuple[str, str], str] = {}
        self.layers: List[LayerMeta] = list(layers) if layers is not None else [
            LayerMeta("gtl", "board", "signal", "top"),
            LayerMeta("gbl", "board", "signal", "bottom"),
            LayerMeta("gts", "board", "solder_mask", "top"),
            LayerMeta("gto", "board", "silk_screen", "top"),
            LayerMeta("gko", "board", "rout", "none"),
            LayerMeta("drl", "board", "drill", "none"),
            LayerMeta("steel", "misc", "document", "none"),
        ]
        self.features: Dict[str, List[Dict[str, object]]] = {}
        if features is not None:
            for name, items in features.items():
                self.features[name] = [deepcopy(item) for item in items]
        else:
            self.features = {
                "gtl": [
                    {"type": "surface", "symbol": "", "selected": False, "tag": "gtl_surf"},
                    {"type": "line", "symbol": "r100", "selected": False, "tag": "gtl_trace", "covered": False},
                    {"type": "line", "symbol": "r100", "selected": False, "tag": "gtl_outline", "covered": True},
                    {"type": "pad", "symbol": "r600", "selected": False, "tag": "gtl_pad"},
                ],
                "gbl": [
                    {"type": "surface", "symbol": "", "selected": False, "tag": "gbl_surf"},
                    {"type": "line", "symbol": "r100", "selected": False, "tag": "gbl_trace", "covered": False},
                    {"type": "pad", "symbol": "r600", "selected": False, "tag": "gbl_pad"},
                ],
                "gts": [
                    {"type": "surface", "symbol": "", "selected": False, "tag": "gts_surf"},
                ],
            }
        self.units = units
        self.work_layer = work_layer
        self.displayed_layers: List[str] = list(displayed) if displayed is not None else ([work_layer] if work_layer else [])
        self.affected_layers: List[str] = list(affected) if affected is not None else []
        self.dfm_creates_plus_layers = dfm_creates_plus_layers
        self.fill_to_outline_creates_features = fill_to_outline_creates_features
        self.fill_leaves_original_selected = fill_leaves_original_selected

        self.commands: List[Tuple[str, Dict[str, object]]] = []
        self.open_checklists: Set[str] = set()
        self.checklist_params: Dict[str, str] = {}
        self.fill_params_state: Dict[str, object] = {}
        self.popup_filter: Dict[str, str] = {}
        self.zero_selection_destructive_ops: List[Tuple[str, Tuple[str, ...]]] = []
        self.multi_layer_sel_ops: List[Tuple[str, Tuple[str, ...]]] = []
        self.fail_on: Dict[str, Callable[[Dict[str, object]], Tuple[str, str]]] = {}
        self.vof_calls = self.von_calls = 0

    def close(self) -> None:
        return None

    def vof(self) -> None:
        if not self._command_scope_active:
            self.vof_calls += 1

    def von(self) -> None:
        if not self._command_scope_active:
            self.von_calls += 1

    def get_active_context(self, *, live: bool = False) -> Tuple[str, str]:
        if self.communication_failed:
            raise GenesisCommunicationError(self._communication_error)
        return self.active_job, self.active_step

    def list_steps(self, job: str, *, fresh: bool = False) -> Tuple[str, ...]:
        if self.communication_failed:
            raise GenesisCommunicationError(self._communication_error)
        return self.steps

    def do_info(self, args: str, units: Optional[str] = "mm") -> Info:
        if self.communication_failed:
            raise GenesisCommunicationError(self._communication_error)
        if args.startswith("-t layer ") and args.endswith(" -d FEAT_HIST"):
            _, step, layer = args.split(" -e ", 1)[1].split(" -d ", 1)[0].rsplit("/", 2)
            if not any(meta.name == layer for meta in self.layers):
                raise RuntimeError(f"图层不存在：{layer}")
            if step != self.active_step:
                return {"gFEAT_HISTtotal": self.other_step_counts.get((step, layer), "0")}
            counts = Counter(f.get("type") for f in self.features.get(layer, ()))
            keys = {"line": "line", "arc": "arc", "surf": "surface", "pad": "pad", "text": "text"}
            return {"gFEAT_HISTtotal": str(counts.total()),
                    **{"gFEAT_HIST" + key: str(counts[kind]) for key, kind in keys.items()}}
        if not args.startswith("-t matrix ") or " -d ROW " not in args:
            raise AssertionError(f"未模拟的矩阵查询：{args}")
        # 保留 GenesisClient.list_layers 的真实列校验和缺省值行为。
        return {
            "gROWname": [layer.name for layer in self.layers],
            "gROWcontext": [layer.context for layer in self.layers],
            "gROWlayer_type": [layer.layer_type for layer in self.layers],
            "gROWside": [layer.side for layer in self.layers],
        }

    def do_info_text(self, args: str, units: Optional[str] = "mm") -> str:
        if self.communication_failed:
            raise GenesisCommunicationError(self._communication_error)
        match = re.fullmatch(r"-t layer -e [^/]+/[^/]+/([^/]+?) -d FEATURES( -o select)?", args.strip())
        if not match or units != "mm":
            raise AssertionError(f"未模拟的图元查询：{args}，单位 {units}")
        layer, selected_only = match.groups()
        if not any(meta.name == layer for meta in self.layers):
            raise RuntimeError(f"图层不存在：{layer}")
        rows = [f"### Layer - {layer} features data ###"]
        for feature in self.features.get(layer, []):
            if selected_only and not feature.get("selected"):
                continue
            # 用 tag、符号等内容确定仿真位置，复制、换序或改选区不改变图元本身。
            data = {k: v for k, v in feature.items() if k != "selected"}
            x, y = divmod(zlib.crc32(json.dumps(data, sort_keys=True).encode()), 65536)
            sign = "N" if feature.get("polarity") in ("negative", "N") else "P"
            symbol = feature.get("symbol") or "r100"
            kind = feature["type"]
            if kind == "surface":
                rows.extend((f"#S {sign} 0", f"#OB {x} {y} I", f"#OS {x+1} {y}", f"#OS {x+1} {y+1}",
                             f"#OS {x} {y+1}", f"#OS {x} {y}", "#OE", "#SE"))
            elif kind == "line":
                rows.append(f"#L {x} {y} {x+1} {y} {symbol} {sign} 0")
            elif kind == "arc":
                rows.append(f"#A {x+1} {y} {x} {y+1} {x} {y} {symbol} {sign} 0 N")
            elif kind == "pad":
                rows.append(f"#P {x} {y} {symbol} {sign} 0 0 N")
            elif kind == "text":
                rows.append(f"#T {x} {y} standard {sign} 0 N 1 1 1 'text'")
            else:
                raise AssertionError(f"未模拟的图元类型：{kind}")
        return "\n".join(rows) + "\n"

    def open_step(self, job: str, step: str) -> None:
        self.commands.append(("open_step", {"job": job, "step": step}))
        hook = self.fail_on.get("open_step")
        if hook:
            hook({"job": job, "step": step})
        self.active_job = job
        self.active_step = step

    def aux(self, command: str, **params: object) -> Tuple[str, str]:
        self.commands.append((f"aux:{command}", dict(params)))
        return "0", ""

    def _active_targets(self) -> List[str]:
        if self.affected_layers:
            return list(dict.fromkeys(self.affected_layers))
        return [self.work_layer] if self.work_layer else []

    def _ensure_layer(self, name: str, *, context: str = "misc", layer_type: str = "document") -> None:
        if not any(layer.name.casefold() == name.casefold() for layer in self.layers):
            self.layers.append(LayerMeta(name, context, layer_type, "none"))
        self.features.setdefault(name, [])

    def _selected_in_targets(self) -> int:
        return sum(1 for layer in self._active_targets()
                   for feat in self.features.get(layer, []) if feat.get("selected"))

    def _trigger_comm_failure(self, message: str) -> None:
        self._communication_error = message
        raise GenesisCommunicationError(message)

    def com(self, command: str, **params: object) -> Tuple[str, str]:
        if self.communication_failed:
            raise GenesisCommunicationError(self._communication_error)
        self.commands.append((command, dict(params)))

        hook = self.fail_on.get(command)
        if hook is not None:
            result = hook(dict(params))
            if result is not None:
                return result

        if command == "get_units":
            return "0", self.units
        if command == "units":
            self.units = str(params["type"])
            return "0", ""
        if command == "get_work_layer":
            return "0", self.work_layer
        if command == "get_affect_layer":
            return "0", " ".join(self.affected_layers)
        if command == "get_disp_layers":
            return "0", " ".join(self.displayed_layers)
        if command == "clear_layers":
            self.displayed_layers.clear()
            self.work_layer = ""
            return "0", ""
        if command == "display_layer":
            name = str(params["name"])
            if params.get("display", "yes") == "yes":
                if name not in self.displayed_layers:
                    self.displayed_layers.append(name)
            elif name in self.displayed_layers:
                self.displayed_layers.remove(name)
            return "0", ""
        if command == "work_layer":
            self.work_layer = str(params["name"])
            return "0", ""
        if command == "affected_layer":
            mode = str(params.get("mode", ""))
            affected = str(params.get("affected", ""))
            if mode == "all" and affected == "no":
                self.affected_layers.clear()
            elif mode == "single" and affected == "yes":
                name = str(params["name"])
                if name not in self.affected_layers:
                    self.affected_layers.append(name)
            elif mode == "single" and affected == "no":
                name = str(params["name"])
                if name in self.affected_layers:
                    self.affected_layers.remove(name)
            return "0", ""
        if command == "sel_clear_feat":
            for layer in self._active_targets():
                for feat in self.features.get(layer, []):
                    feat["selected"] = False
            return "0", ""
        if command == "get_select_count":
            return "0", str(self._selected_in_targets())
        if command == "filter_reset":
            self.popup_filter.clear()
            return "0", ""
        if command == "filter_set":
            for key in ("feat_types", "polarity", "include_syms"):
                if key in params:
                    self.popup_filter[key] = str(params[key])
            return "0", ""
        if command == "sel_multi_feat":
            targets = self._active_targets()
            if len(targets) > 1:
                self.multi_layer_sel_ops.append((command, tuple(targets)))
            types = set(str(params.get("feat_types", "")).split(";")) - {""}
            syms = set(str(params.get("include_syms", "")).split(";")) - {""}
            for layer in targets:
                for feat in self.features.get(layer, []):
                    type_ok = not types or feat.get("type") in types
                    sym_ok = not syms or feat.get("symbol") in syms
                    if type_ok and sym_ok:
                        feat["selected"] = True
            return "0", ""
        if command == "sel_ref_feat":
            targets = self._active_targets()
            if len(targets) > 1:
                self.multi_layer_sel_ops.append((command, tuple(targets)))
            ref_layers = [n for n in str(params.get("layers", "")).split(";") if n]
            mode = str(params.get("mode", "touch"))
            ref_types = set(str(params.get("f_types", "")).split(";")) - {""}
            ref_pols = set(str(params.get("polarity", "")).split(";")) - {""}
            ref_syms = set(str(params.get("include_syms", "")).split(";")) - {""}
            legacy_outline = not self.popup_filter and ref_types == {"line", "arc"}
            target_types = (set(self.popup_filter.get("feat_types", "").split(";")) - {""}
                            if self.popup_filter else (ref_types if legacy_outline else set()))
            target_pols = set(self.popup_filter.get("polarity", "").split(";")) - {""}
            target_syms = set(self.popup_filter.get("include_syms", "").split(";")) - {""}
            ref_feats = [
                ref for r in ref_layers for ref in self.features.get(r, [])
                if legacy_outline or (
                    (not ref_types or ref.get("type") in ref_types)
                    and (not ref_pols or ("negative" if ref.get("polarity") in ("negative", "N") else "positive") in ref_pols)
                    and (not ref_syms or str(ref.get("symbol") or "r100") in ref_syms)
                )
            ]
            ref_tags = {f.get("hole_id") for f in ref_feats if f.get("hole_id")}
            ref_has_surface = any(f.get("type") == "surface" for f in ref_feats)
            for layer in targets:
                for feat in self.features.get(layer, []):
                    if target_types and feat.get("type") not in target_types:
                        continue
                    pol = "negative" if feat.get("polarity") in ("negative", "N") else "positive"
                    if target_pols and pol not in target_pols:
                        continue
                    if target_syms and str(feat.get("symbol") or "r100") not in target_syms:
                        continue
                    if not ref_feats:
                        continue
                    if mode == "cover":
                        geometry = {k: v for k, v in feat.items() if k != "selected"}
                        matches = params.get("use") == "filter" and any(
                            geometry == {k: v for k, v in ref.items() if k != "selected"} for ref in ref_feats
                        )
                        if matches or feat.get("hole_id") in ref_tags or (
                                ref_has_surface and feat.get("covered", False)):
                            feat["selected"] = True
                    elif ref_tags:
                        if feat.get("hole_id") in ref_tags:
                            feat["selected"] = True
                    else:
                        feat["selected"] = True
            return "0", ""
        if command == "sel_reverse":
            targets = self._active_targets()
            if len(targets) > 1:
                self.multi_layer_sel_ops.append((command, tuple(targets)))
            for layer in targets:
                for feat in self.features.get(layer, []):
                    feat["selected"] = not bool(feat.get("selected"))
            return "0", ""
        if command in ("sel_copy_other", "sel_move_other"):
            targets = self._active_targets()
            if len(targets) > 1:
                self.multi_layer_sel_ops.append((command, tuple(targets)))
            dest = str(params["target_layer"])
            invert = str(params.get("invert", "no")) == "yes"
            self._ensure_layer(dest)
            has_sel = self._selected_in_targets() > 0
            if not has_sel and command == "sel_move_other":
                self.zero_selection_destructive_ops.append((command, tuple(targets)))
            for layer in targets:
                src_list = self.features.get(layer, [])
                kept = []
                for feat in src_list:
                    take = bool(feat.get("selected")) if has_sel else True
                    if take:
                        copied = deepcopy(feat)
                        copied["selected"] = False
                        if invert:
                            copied["polarity"] = "negative"
                        self.features[dest].append(copied)
                        if command == "sel_copy_other":
                            feat["selected"] = False
                            kept.append(feat)
                    else:
                        kept.append(feat)
                self.features[layer] = kept
            return "0", ""
        if command == "sel_delete":
            targets = self._active_targets()
            if len(targets) > 1:
                self.multi_layer_sel_ops.append((command, tuple(targets)))
            has_sel = self._selected_in_targets() > 0
            if not has_sel:
                self.zero_selection_destructive_ops.append((command, tuple(targets)))
            for layer in targets:
                if has_sel:
                    self.features[layer] = [f for f in self.features.get(layer, []) if not f.get("selected")]
                else:
                    self.features[layer] = []
            return "0", ""
        if command == "sel_contourize":
            targets = self._active_targets()
            if len(targets) > 1:
                self.multi_layer_sel_ops.append((command, tuple(targets)))
            for layer in targets:
                feats = self.features.get(layer, [])
                neg_holes = [f.get("hole_id") for f in feats if f.get("polarity") == "negative" and f.get("hole_id")]
                if feats:
                    item: Dict[str, object] = {
                        "type": "surface", "symbol": "", "selected": False,
                        "tag": f"{layer}_contourized", "preserved_holes": tuple(neg_holes),
                    }
                    self.features[layer] = [item]
            return "0", ""
        if command == "sel_break_isl_hole":
            targets = self._active_targets()
            islands = str(params["islands_layer"])
            holes = str(params["holes_layer"])
            self._ensure_layer(islands)
            self._ensure_layer(holes)
            if targets and self.features.get(targets[0]):
                self.features[islands].append({
                    "type": "surface", "symbol": "", "selected": False, "tag": "island_solid",
                })
                # 模拟一个小网格孔 (200 um) 和一个真实大开窗 (1200 um)
                self.features[holes].extend([
                    {"type": "surface", "symbol": "", "selected": False, "size_um": 200.0, "hole_id": "grid_cell"},
                    {"type": "surface", "symbol": "", "selected": False, "size_um": 1200.0, "hole_id": "big_window"},
                ])
            return "0", ""
        if command == "sel_resize":
            targets = self._active_targets()
            if len(targets) > 1:
                self.multi_layer_sel_ops.append((command, tuple(targets)))
            delta = float(str(params.get("size", "0")))
            for layer in targets:
                kept = []
                for feat in self.features.get(layer, []):
                    size_um = float(feat.get("size_um", 1000.0)) + delta
                    if size_um > 0:
                        updated = deepcopy(feat)
                        updated["size_um"] = size_um
                        kept.append(updated)
                self.features[layer] = kept
            return "0", ""
        if command == "fill_params":
            self.fill_params_state = dict(params)
            return "0", ""
        if command == "sel_fill":
            targets = self._active_targets()
            if len(targets) > 1:
                self.multi_layer_sel_ops.append((command, tuple(targets)))
            fill_type = str(self.fill_params_state.get("type", "standard"))
            for layer in targets:
                if not self.features.get(layer):
                    continue
                if fill_type == "standard":
                    new_grid = {
                        "type": "line", "symbol": f"r{self.fill_params_state.get('std_line_width', '200')}",
                        "selected": False, "tag": "mesh_grid",
                        "step_dist": str(self.fill_params_state.get("std_step_dist", "")),
                    }
                    if self.fill_leaves_original_selected:
                        for feat in self.features[layer]:
                            feat["selected"] = True
                        self.features[layer].append(new_grid)
                    else:
                        self.features[layer] = [new_grid]
                else:
                    self.features[layer] = [{
                        "type": "surface", "symbol": "", "selected": False, "tag": "solid_fill",
                    }]
            return "0", ""
        if command == "copy_layer":
            src = str(params["source_layer"])
            dst = str(params["dest_layer"])
            mode = str(params.get("mode", "replace"))
            self._ensure_layer(dst)
            copied = [deepcopy(f) for f in self.features.get(src, [])]
            if mode == "replace":
                self.features[dst] = copied
            else:
                self.features[dst].extend(copied)
            return "0", ""
        if command == "delete_layer":
            name = str(params["layer"])
            self.layers = [l for l in self.layers if l.name.casefold() != name.casefold()]
            self.features.pop(name, None)
            return "0", ""
        if command == "chklist_single":
            self.open_checklists.add(str(params["action"]))
            return "0", ""
        if command == "chklist_cupd":
            self.checklist_params[str(params["chklist"])] = str(params["params"])
            return "0", ""
        if command == "chklist_run":
            chk = str(params["chklist"])
            if self.dfm_creates_plus_layers:
                for layer in self.affected_layers:
                    self._ensure_layer(layer + "+++")
            if chk == "valor_dfm_fill_to_outline":
                p = self.checklist_params.get(chk, "")
                suffix = "_cu"
                marker = "(pp_suffix="
                idx = p.find(marker)
                if idx >= 0:
                    end = p.find(")", idx)
                    if end > idx:
                        suffix = p[idx + len(marker):end]
                for layer in self.affected_layers:
                    out = layer + suffix
                    self._ensure_layer(out, context="board", layer_type="signal")
                    if self.fill_to_outline_creates_features:
                        self.features[out].append({
                            "type": "surface", "symbol": "", "selected": False, "tag": f"{layer}_drawn_cu",
                        })
            return "0", "chklist ok"
        if command == "chklist_close":
            self.open_checklists.discard(str(params["chklist"]))
            return "0", ""
        raise AssertionError(f"未模拟的 Genesis 命令：{command}")
