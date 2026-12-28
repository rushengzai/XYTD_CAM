"""Drl export fake."""

from __future__ import annotations

from dataclasses import replace
from decimal import Decimal
from pathlib import Path
from unittest.mock import Mock
if __package__:
    from .fakes import FakeTransport, PanelFake, isolate_step_naming
else:
    from fakes import FakeTransport, PanelFake, isolate_step_naming


_DRL = (b"M48\r\nMETRIC,LZ\r\nVER,1\r\nFMAT,2\r\nT01C0.201\r\n"
        b"DETECT,ON\r\nATC,ON\r\n%\r\nG93X0Y0\r\n"
        b"T01\nX0.000Y1.000\nX1.000Y2.000G85X3.000Y2.000\nM30\r\n")
_OLD_DRL = _DRL.replace(b"X0.000", b"X4.000")
_FEATURES = "#P 0 1 r201 P 0 0 N\n#L 1 2 3 2 r201 P 0\n"
_TABLE = """set ncrepTOOL=(1 1)
set ncrepSIZE=(201 201)
set ncrepHITS=(1 1)
set ncrepSHAPE=(hole slot)
set ncrepTYPE=(Plate Plate)
set ncrepFINISH_SIZE=(-1 -1)
set ncrepSTEP=(.overlay .overlay)
"""


class FakeGenesis(PanelFake):
    def __init__(self):
        self.layers = {"f01", "f02"}
        self.steps = {"pnl", "edit"}
        self.sr_steps = {}
        self.rotated_steps = {}
        self.flipped_steps = {}
        self.units = "inch"
        self.work_layer = ""
        self.affected = set()
        self.displayed = []
        self.calls = Mock()
        self.failure = ""
        self.profile = dict(gPROF_LIMITSxmin="0", gPROF_LIMITSymin="0", gPROF_LIMITSxmax="250", gPROF_LIMITSymax="300")
        self.features = _FEATURES
        # 源层和展平后回显分开，便于模拟清孔后才出现的差异。
        self.source_features = _FEATURES
        self.source_tools = ("set gTOOLdrill_size=(201 201)\nset gTOOLfinish_size=(0 0)\n"
                             "set gTOOLshape=(hole slot)\nset gTOOLtype=(plated plated)\n"
                             "set gTOOLtype2=(standard standard)\nset gTOOLcount=(1 1)\n"
                             "set gTOOLmin_tol=(0 0)\nset gTOOLmax_tol=(0 0)\n")
        self.table = _TABLE
        self.output = _DRL
        self.nc = ""
        self._filter_types = ()
        self._filter_polarity = ""
        self._filter_syms = ()
        self._filter_attrs = []
        self._selected_lines = []
        self.select_count_override = None
        self.live = ("JobX", "pnl")

    def get_active_context(self, *, live=False):
        if not live:
            return super().get_active_context()
        self.calls.get_active_context(live=True)
        return self.live

    def do_info_text(self, args, units="mm"):
        self.calls.do_info_text(args, units=units)
        layer = args.split()[3].split("/")[-1]
        header = f"### Layer - {layer} features data ###\n"
        if args.endswith(" -d TOOL -o break_sr"):
            return self.source_tools
        if units == "mm" and args.endswith(" -d FEATURES -o break_sr"):
            return header + self.source_features
        if units not in ("mm", "inch") or not args.endswith(" -d FEATURES"):
            raise AssertionError(args)
        if units == "mm":
            return header + self.features
        rows = []
        for line in self.features.splitlines():
            body, sep, attrs = line.partition(";")
            fields = body.split()
            if fields[0] in ("#P", "#L"):
                index = 5 if fields[0] == "#L" else 3
                for i in range(1, index):
                    fields[i] = format(Decimal(fields[i]) / Decimal("25.4"), ".7f")
                fields[index] = "r" + format(Decimal(fields[index][1:]) / Decimal("25.4"), ".3f")
            rows.append(" ".join(fields) + sep + attrs)
        return header + "\n".join(rows)

    def do_info(self, args, units="mm"):
        self.calls.do_info(args, units=units)
        _, _, _, entity, _, field = args.split()[:6]
        if field == "STEPS_LIST":
            return {"gSTEPS_LIST": sorted(self.steps)}
        if field == "PROF_LIMITS":
            return self.profile
        if field == "ROW":
            return {"gROWname": sorted(self.layers),
                    "gROWcontext": ["board" if n == "f01" else "misc" for n in sorted(self.layers)],
                    "gROWlayer_type": ["drill"] * len(self.layers), "gROWside": ["none"] * len(self.layers)}
        step = entity.rsplit("/", 1)[-1]
        if field == "SR":
            return {"gSRstep": list(self.sr_steps.get(step, ()))}
        if field == "ATTR":
            if step in self.rotated_steps:
                return {"gATTRname": ".rotated_of", "gATTRval": self.rotated_steps[step]}
            if step in self.flipped_steps:
                return {"gATTRname": [".flipped_of"], "gATTRval": [self.flipped_steps[step]]}
            return {"gATTRname": [], "gATTRval": []}
        raise AssertionError(args)

    def drill_events(self):
        """按实际命令还原每次清孔的对象，以及同步和展平的先后顺序。"""
        job = step = None
        affected = set()
        events = []
        for item in self.calls.com.call_args_list:
            command, params = item.args[0], item.kwargs
            if command == "open_entity":
                job, step = params["job"], params["name"]
                affected.clear()
            elif command == "affected_layer":
                layers = self.layers if params["mode"] == "all" else {params["name"]}
                if params["affected"] == "yes":
                    affected.update(layers)
                else:
                    affected.difference_update(layers)
            elif command == "chklist_run":
                events.append((command, job, step, tuple(sorted(affected))))
            elif command == "update_dependent_step":
                events.append((command, params["job"], params["step"]))
            elif command == "flatten_layer":
                events.append((command, job, step, params["source_layer"]))
        return events

    def com(self, command, **params):
        self.calls.com(command, **params)
        if command == self.failure:
            return "19", "test error"
        if command == "get_units":
            return "0", self.units
        if command == "get_work_layer":
            return "0", self.work_layer
        if command == "get_affect_layer":
            return "0", " ".join(sorted(self.affected))
        if command == "get_disp_layers":
            return "0", " ".join(self.displayed)
        if command == "open_entity":
            self.live = (params["job"], params["name"])
            return "0", " 0 "
        if command == "units":
            self.units = params["type"]
        elif command == "work_layer":
            self.work_layer = params["name"]
        elif command == "clear_layers":
            self.displayed.clear()
        elif command == "display_layer":
            name = params.get("name", "")
            if params.get("display") == "yes":
                if name and name not in self.displayed:
                    self.displayed.append(name)
            elif name in self.displayed:
                self.displayed.remove(name)
        elif command == "affected_layer":
            if params.get("mode") == "all":
                self.affected = set(self.layers) if params.get("affected") == "yes" else set()
            else:
                name = params.get("name", "")
                if params.get("affected") == "yes" and name:
                    self.affected.add(name)
                else:
                    self.affected.discard(name)
        elif command == "create_layer":
            self.layers.add(params["layer"])
        elif command == "delete_layer":
            self.layers.remove(params["layer"])
        elif command == "ncset_cur":
            self.nc = " ".join(params[key] for key in ("job", "step", "layer", "ncset"))
        elif command == "ncd_get_current":
            return "0", self.nc
        elif command == "ncd_tools_table":
            Path(params["path"]).write_text(self.table, encoding="ascii")
        elif command == "ncd_ncf_export":
            path = Path(params["dir"])
            (path / params["name"]).write_bytes(self.output)
            (path / "output.log").touch()
        elif command == "sel_clear_feat":
            self._selected_lines = []
        elif command == "filter_reset":
            self._filter_types = ()
            self._filter_polarity = ""
            self._filter_syms = ()
            self._filter_attrs = []
        elif command == "filter_set":
            self._filter_types = tuple(t for t in params.get("feat_types", "").split(";") if t)
            self._filter_polarity = params.get("polarity", "")
            self._filter_syms = tuple(s for s in params.get("include_syms", "").split(";") if s)
        elif command == "filter_atr_set":
            attr = params.get("attribute", "")
            opt = params.get("option")
            self._filter_attrs.append(f"{attr}={opt}" if opt else attr)
        elif command == "filter_area_end":
            selected = []
            for idx, line in enumerate(self.features.splitlines()):
                body, _, attrs = line.partition(";")
                fields = body.split()
                if not fields:
                    continue
                kind = "pad" if fields[0] in ("#P", "P") else ("line" if fields[0] in ("#L", "L") else "")
                if self._filter_types and kind not in self._filter_types:
                    continue
                pol = "positive" if (len(fields) > 4 and fields[4] == "P") else ""
                if self._filter_polarity and pol != self._filter_polarity:
                    continue
                sym = fields[3] if kind == "pad" and len(fields) > 3 else ""
                if self._filter_syms and sym not in self._filter_syms:
                    continue
                tokens = {t.casefold() for t in attrs.replace(",", " ").replace(";", " ").split() if t}
                if any(req.casefold() not in tokens for req in self._filter_attrs):
                    continue
                selected.append(idx)
            self._selected_lines = selected
        elif command == "get_select_count":
            count = len(self._selected_lines) if self.select_count_override is None else self.select_count_override
            return "0", str(count)
        elif command == "sel_change_sym":
            if self.units != "mm":
                raise AssertionError(f"sel_change_sym must run in mm units, got {self.units!r}")
            if self.affected != {self.work_layer}:
                raise AssertionError(
                    f"sel_change_sym must isolate affected layers to work layer {self.work_layer!r}, "
                    f"got {sorted(self.affected)!r}"
                )
            new_sym = params["symbol"]
            lines = self.features.splitlines()
            for idx in self._selected_lines:
                body, sep, attrs = lines[idx].partition(";")
                fields = body.split()
                fields[3] = new_sym
                lines[idx] = " ".join(fields) + sep + attrs
            self.features = "\n".join(lines) + ("\n" if self.features.endswith("\n") else "")
        return "0", ""
