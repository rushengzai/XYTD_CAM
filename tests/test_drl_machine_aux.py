"""未选补强、电磁膜钻层只可按成组矩阵证据共存。"""

from dataclasses import replace
import os
from pathlib import Path
import unittest
from unittest.mock import patch

if __package__:
    from .test_output_drl_xytd import _DoubleSided, _JOB, isolate_step_naming
else:
    from test_output_drl_xytd import _DoubleSided, _JOB, isolate_step_naming

from xytd_cam.modules.drl.drl_machine import MACHINE
from xytd_cam.modules.drl.selection import check_xytd_matrix
from xytd_cam.modules.drl.service import OutputDrlService
from xytd_cam.contracts import LayerMeta, OutputDrlRequest
from tests.temp_paths import temp_dir

_MAIN = (LayerMeta("gtl", "board", "signal", "top"), LayerMeta("gbl", "board", "signal", "bottom"),
         LayerMeta("f01", "board", "drill"))
_DXF = "2s12345a0-fr4-1-3-250x180x--48pcs.dxf"
_FR4_DRL = (LayerMeta("fr4-drl", "board", "drill"), LayerMeta(_DXF, "misc", "signal"),
            LayerMeta("fr4-b", "misc", "signal"))
_FR4 = (LayerMeta("fr4", "board", "drill"), LayerMeta("fr4.dxf", "misc", "signal"),
        LayerMeta("fr41-b", "misc", "signal"), LayerMeta("fr42-b", "misc", "signal"))
_YM = (LayerMeta("ym-1.drl", "board", "drill"), LayerMeta("ym-2.drl", "board", "drill"),
       LayerMeta("ym-1", "misc", "drill"), LayerMeta("ym-2", "misc", "drill"))
_GROUPS = (_FR4_DRL, _FR4, _YM)


def _full_matrix(layers):
    fields = ("name", "context", "layer_type", "side")
    data = {"gROW" + key: [getattr(row, key) for row in layers] for key in fields}
    data["gROWrow"] = [str(i + 1) for i in range(len(layers))]
    for key, value in (("drl_start", "gtl"), ("drl_end", "gbl")):
        data["gROW" + key] = [value if r.context == "board" and r.layer_type == "drill" else "" for r in layers]
    return data


def _check(layers, **kwargs):
    check_xytd_matrix(layers, read_matrix=lambda: _full_matrix(layers), **kwargs)


class _WithSpans(_DoubleSided):
    def __init__(self):
        super().__init__()
        self.full_reads = 0
        self.changed_at = 0

    def do_info(self, args, units="mm"):
        data = super().do_info(args, units)
        if args == f"-t matrix -e {_JOB}/matrix -d ROW":
            self.full_reads += 1
            layers = [LayerMeta(*row) for row in zip(*(data["gROW" + key] for key in
                      ("name", "context", "layer_type", "side")), strict=True)]
            data = _full_matrix(layers)
            if self.full_reads == self.changed_at:
                data["gROWdrl_end"][data["gROWname"].index("ym-2.drl")] = "gtl"
        return data


class AuxiliaryMatrixTests(unittest.TestCase):
    def test_evidence_must_match_exact_group_and_job(self):
        for group in _GROUPS:
            _check((*group, *_MAIN), job=_JOB)
            for row in group:
                base = (*_MAIN, *(r for r in group if r != row))
                if row.context == "misc" or group == _YM:
                    with self.subTest(missing=row.name), self.assertRaises(ValueError):
                        _check(base, job=_JOB)
                for changed in (replace(row, context="misc" if row.context == "board" else "board"),
                                replace(row, layer_type="document"), replace(row, side="inner"),
                                replace(row, name=row.name + "-extra")):
                    with self.subTest(changed=changed), self.assertRaises(ValueError):
                        _check((*base, changed), job=_JOB)
                with self.subTest(duplicate=row.name), self.assertRaises(ValueError):
                    _check((*_MAIN, *group, replace(row, name=row.name.upper())), job=_JOB)
        for wrong in ("", "2s12345a1", "2p12345a0", "2s12345a0-s-s"):
            with self.subTest(job=wrong), self.assertRaises(ValueError):
                _check((*_MAIN, *_FR4_DRL), job=wrong)
        _check((*_MAIN, *_FR4_DRL), job=_JOB.removesuffix("-s").upper())

    def test_no_empty_layer_fallback_or_other_board_drill_for_paired_groups(self):
        for group in _GROUPS:
            for extra in ((LayerMeta("blind", "board", "drill"),), (LayerMeta("f02-jg", "board", "drill"),),
                          (LayerMeta("inner", "board", "signal", "inner"),), _YM if group != _YM else _FR4):
                with self.subTest(extra=extra), self.assertRaises(ValueError):
                    _check((*_MAIN, *group, *extra), job=_JOB, empty=lambda name: True)
        for group in (_FR4, _FR4_DRL):
            with self.assertRaises(ValueError):
                _check((*_MAIN, *group, LayerMeta("another-fr4.dxf", "misc", "signal")), job=_JOB)
        for name in ("fr4.dxf", "other-" + _DXF, _DXF.replace("pcs", "jobs"), _DXF.replace("fr4", "sus")):
            with self.subTest(source=name), self.assertRaises(ValueError):
                _check((*_MAIN, _FR4_DRL[0], replace(_FR4_DRL[1], name=name), _FR4_DRL[2]), job=_JOB)

    def test_full_rows_must_match_projection_including_non_drill_rows(self):
        layers = (*_MAIN, *_YM)
        with self.assertRaisesRegex(ValueError, "缺少完整矩阵"):
            check_xytd_matrix(layers, job=_JOB)
        for key in _full_matrix(layers):
            for fault in ("missing", "short", "scalar", "bad"):
                with self.subTest(key=key, fault=fault):
                    data = _full_matrix(layers)
                    if fault == "missing":
                        del data[key]
                    elif fault == "short":
                        data[key].pop()
                    elif fault == "scalar":
                        data[key] = "x"
                    else:
                        data[key][0] = None
                    with self.assertRaisesRegex(ValueError, "完整矩阵"):
                        check_xytd_matrix(layers, job=_JOB, read_matrix=lambda: data)
        for key in ("row", "name", "context", "layer_type", "side"):
            data = _full_matrix(layers)
            data["gROW" + key][0] = "changed"
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, "完整矩阵"):
                check_xytd_matrix(layers, job=_JOB, read_matrix=lambda: data)

    def test_blank_row_preserves_indices_and_missing_or_wrong_drill_span_stops(self):
        for group in _GROUPS:
            layers = (*_MAIN, *group)
            data = _full_matrix((_MAIN[0], LayerMeta("", "", "", ""), *layers[1:]))
            check_xytd_matrix(layers, job=_JOB, read_matrix=lambda: data)
            data["gROWdrl_start"][1] = "gtl"
            with self.assertRaisesRegex(ValueError, "空行"):
                check_xytd_matrix(layers, job=_JOB, read_matrix=lambda: data)
            for row in layers:
                if row.context != "board" or row.layer_type != "drill":
                    continue
                for start, end in (("", "gbl"), ("gtl", ""), ("gtl", "gtl"), ("missing", "gbl"), ("gbl", "gtl")):
                    data = _full_matrix(layers)
                    pos = data["gROWname"].index(row.name)
                    data["gROWdrl_start"][pos], data["gROWdrl_end"][pos] = start, end
                    with self.subTest(name=row.name, span=(start, end)), self.assertRaisesRegex(ValueError, "起止层"):
                        check_xytd_matrix(layers, job=_JOB, read_matrix=lambda: data)

    def test_matching_drill_spans_must_cover_both_copper_rows_in_order(self):
        layers = (_MAIN[0], LayerMeta("inside", "board", "solder_mask"), *_MAIN[1:], *_YM)
        for start, end in (("gbl", "gtl"), ("inside", "gbl"), ("gtl", "inside")):
            data = _full_matrix(layers)
            for i, item in enumerate(layers):
                if item.context == "board" and item.layer_type == "drill":
                    data["gROWdrl_start"][i], data["gROWdrl_end"][i] = start, end
            with self.subTest(span=(start, end)), self.assertRaisesRegex(ValueError, "覆盖双面铜层"):
                check_xytd_matrix(layers, job=_JOB, read_matrix=lambda: data)

    def test_ordinary_main_and_previous_groups_need_no_new_query(self):
        for layers in (_MAIN, (*_MAIN, LayerMeta("fr4-f01", "board", "drill"))):
            check_xytd_matrix(layers, job=_JOB, read_matrix=lambda: self.fail("不应读取整张矩阵"))


class AuxiliaryServiceTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(temp_dir())).resolve()
        isolate_step_naming(self, root)
        self.enterContext(patch.dict(os.environ, dict.fromkeys(("GENESIS_DIR", "GENESIS_TMP", "TEMP", "LOCALAPPDATA"),
                                                             str(root))))
        self.enterContext(patch("xytd_cam.modules.drl.service.check_drl_dependencies", return_value=None))
        self.root = root

    def _setup_group(self, group):
        temporary = self.enterContext(temp_dir(dir=self.root))
        self.enterContext(patch.dict(os.environ, {"GENESIS_TMP": temporary}))
        client = _WithSpans()
        for row in group:
            client.metadata[row.name] = (row.context, row.layer_type, row.side)
            client.layers.add(row.name)
        request = OutputDrlRequest(_JOB, "pnl", str(self.root / group[0].name), ("f01",), machine=MACHINE)
        return client, OutputDrlService(client, _JOB, "pnl"), request

    def test_only_f01_can_be_selected_cleaned_or_exported(self):
        for group in _GROUPS:
            client, service, request = self._setup_group(group)
            before = set(client.layers)
            for row in group:
                for layers in ((row.name,), ("f01", row.name)):
                    with self.subTest(layers=layers):
                        failure = service.run(replace(request, layers=layers))
                        self.assertFalse(failure.ok)
                        self.assertIn("pnl/f01", failure.message)
                        self.assertFalse(client.drill_events())
            result = service.run(request)
            self.assertTrue(result.ok, result.message)
            self.assertEqual(client.full_reads, 2)
            self.assertEqual(result.exported_files, ("2S12345A0-S F01_.DRL",))
            self.assertEqual(client.drill_events(), [
                ("chklist_run", _JOB, "edit", ("f01",)), ("chklist_run", _JOB, "pnl", ("f01",)),
                ("flatten_layer", _JOB, "pnl", "f01"),
            ])
            self.assertEqual(client.layers, before)
            self.assertFalse(any(c.args[0] == "delete_layer" and c.kwargs["layer"] in before
                                 for c in client.calls.com.call_args_list))

    def test_changed_span_stops_at_each_matrix_read(self):
        for changed in (1, 2):
            client, service, request = self._setup_group(_YM)
            client.changed_at = changed
            result = service.run(request)
            self.assertFalse(result.ok)
            self.assertIn("辅钻起止层", result.message)
            self.assertEqual(client.full_reads, changed)
            self.assertEqual(bool(client.drill_events()), changed == 2)
            self.assertTrue(all(e[0] == "chklist_run" and e[-1] == ("f01",) for e in client.drill_events()))
            self.assertFalse(any(Path(request.output_dir).rglob("*.DRL")))

    def test_wrong_source_role_at_first_read_or_after_cleanup_never_flattens(self):
        for group in _GROUPS:
            for after in (False, True):
                with self.subTest(group=group[0].name, after=after):
                    client, service, request = self._setup_group(group)
                    original = client.com

                    def change_role():
                        client.metadata[group[-1].name] = ("misc", "document", "none")

                    def change_on_cleanup(command, **kwargs):
                        if command == "chklist_run":
                            change_role()
                        return original(command, **kwargs)

                    if not after:
                        change_role()
                    with patch.object(client, "com", change_on_cleanup):
                        result = service.run(request)
                    self.assertFalse(result.ok, result.message)
                    self.assertIn("BOARD", result.message)
                    self.assertEqual(bool(client.drill_events()), after)
                    self.assertTrue(all(e[0] == "chklist_run" and e[-1] == ("f01",) for e in client.drill_events()))
                    self.assertFalse(any(Path(request.output_dir).rglob("*.DRL")))
