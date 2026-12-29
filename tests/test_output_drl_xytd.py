"""独立机台复用普通钻带服务。仅模拟 Genesis 和机台已部署的回执。"""

from __future__ import annotations

import os
from dataclasses import replace
from pathlib import Path
import unittest
from unittest.mock import call, patch

if __package__:
    from .drl_export_fake import FakeGenesis, _OLD_DRL
    from .drl_lab_fixture import _f01_output, _table
    from .fakes import isolate_step_naming
else:
    from drl_export_fake import FakeGenesis, _OLD_DRL
    from drl_lab_fixture import _f01_output, _table
    from fakes import isolate_step_naming

from xytd_cam.modules.drl.drl_machine import MACHINE
from xytd_cam.modules.drl.drl_machine_hook import execute
from xytd_cam.modules.drl.basics import parse_drl
from xytd_cam.modules.drl.review import check_xytd_output, check_xytd_tools, load_review, read_review, review_id
from xytd_cam.modules.drl.review import store_review
from xytd_cam.modules.output_drl import OutputDrlService
from xytd_cam.contracts import OutputDrlRequest
from tests.temp_paths import temp_dir

_JOB = "2s12345a0-s"
_FEATURES = ("#P 1 1 r201 P 0 0 N\n#P 0 1 r2010 P 0 0 N\n"
             "#P 0 2 r1000 P 0 0 N;.drill_first_last=last\n#L 1 2 3 2 r1000 P 0\n")
_TABLE = """set ncrepTOOL=(1 2 3 3)
set ncrepSIZE=(201 2010 1000 1000)
set ncrepHITS=(1 1 1 1)
set ncrepSHAPE=(hole hole hole slot)
set ncrepTYPE=(Plate Plate Plate Plate)
set ncrepFINISH_SIZE=(201 2010 1000 1000)
set ncrepSTEP=(.overlay .overlay .overlay .overlay)
"""
_SLOT = b"X1.000Y2.000G85X3.000Y2.000\n"
_TAIL = b"X0.000Y2.000\n"
_DRL = (b"M48\r\nMETRIC,LZ\r\nVER,1\r\nFMAT,2\r\nT01C0.201\r\nT02C2.010\r\nT03C1.000\r\n"
        b"DETECT,ON\r\nATC,ON\r\n%\r\nG93X0Y0\r\n"
        b"T01\nX1.000Y1.000\nT02\nX0.000Y1.000\nT03\n" + _SLOT + _TAIL + b"M30\r\n")


class _DoubleSided(FakeGenesis):
    def __init__(self):
        super().__init__()
        self.live = (_JOB, "pnl")
        self.source_features = self.features = _FEATURES
        self.source_tools = (self.source_tools.replace("201 201", "201 2010 1000 1000")
                             .replace("hole slot", "hole hole hole slot").replace("0 0", "0 0 0 0")
                             .replace("1 1", "1 1 1 1").replace("plated plated", "plated plated plated plated")
                             .replace("standard standard", "standard standard standard standard"))
        self.output, self.table = _DRL, _TABLE
        self.metadata = {"gtl": ("board", "signal", "top"), "gbl": ("board", "signal", "bottom")}
        self.layers.update(self.metadata)
        self.skip = ""
        self.wrong_job = False
        self.seq = 0

    def _file(self):
        self.seq += 1
        return Path(os.environ["GENESIS_TMP"]) / f"genflex{self.seq:x}.331"

    def _args(self, fields):
        path = self._file()
        path.write_bytes("".join(f"set {k} = ({' '.join(v)})\n" for k, v in fields.items()).encode("ascii"))
        return "x" + path.as_posix()

    def com(self, command, **params):
        if command == "license":
            if (params["op"], params["name"]) != ("installed", "drlopti"):
                raise AssertionError(params)
            if self.skip != "license":
                Path(params["out_file"]).write_bytes(b"drlopti       255\n")
            return "0", ""
        if command == "ncd_auto_all" and self.skip != "set_table":
            sizes = ("201", "2010", "1000", "1000")
            fields = dict(_table(), ncMACHINE=(MACHINE,), ncSIZE=sizes, ncFINISH_SIZE=sizes, ncCOUNT=("1",) * 4,
                          ncTYPE=("Plate",) * 4, ncSHAPE=("hole", "hole", "hole", "slot"),
                          ncSLOTLEN=("0", "0", "0", "2000"))
            sets = ("f01_", "f01_+1", "f01_", "f01_+1", "f01_")
            if self.skip == "single":
                sets = sets[:1]
            elif self.skip == "last":
                sets = sets[:-1]
            elif self.skip == "reordered":
                sets = (sets[1], sets[0], *sets[2:])
            for ncset in sets:
                result = self._file()
                fields["ncSET"] = (ncset,)
                execute(["set_table", "2", self._args(fields), "x" + result.as_posix()])
                if [row.split()[12] for row in result.read_bytes().splitlines()] != [b"1", b"2", b"3", b"3"]:
                    raise AssertionError("配刀回传次序异常")
        if command == "ncd_ncf_export" and self.skip != "out_file":
            head, tail = self._file(), self._file()
            fields = dict(_f01_output(("201", "2010", "1000")), ncMACHINE=(MACHINE,),
                          ncTOOL_HITS=("1", "1", "2"), ncTOOL_SLOT=("no", "no", "yes"),
                          ncHEADER_PATH=(head.as_posix(),), ncEOF_PATH=(tail.as_posix(),),
                          ncTOOL_CHANGE=tuple(self._file().as_posix() for _ in range(3)),
                          ncTOOL_FINISH=tuple(self._file().as_posix() for _ in range(3)))
            execute(["out_file", "1", self._args(fields)])
            # 模拟原生 NC 拼入实际头尾。负例在拼接后注入声明、刀序及换行错误。
            header, eof = head.read_bytes(), tail.read_bytes()
            if not _DRL.startswith(header) or not _DRL.endswith(eof):
                raise AssertionError("Hook 头尾与合成基准不符")
            if self.output.startswith(header) and self.output.endswith(eof):
                self.output = header + self.output[len(header):-len(eof)] + eof
            if self.wrong_job:
                self.nc = "2p54321a0 pnl f01_ f01_"
        return super().com(command, **params)

    def do_info(self, args, units="mm"):
        data = super().do_info(args, units)
        for index, name in enumerate(data.get("gROWname", [])):
            if name in self.metadata:
                data["gROWcontext"][index], data["gROWlayer_type"][index], data["gROWside"][index] = self.metadata[name]
        return data


class IndependentDrlTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(temp_dir())).resolve()
        isolate_step_naming(self, root)
        self.enterContext(patch.dict(os.environ, {"GENESIS_DIR": str(root), "GENESIS_TMP": str(root), "TEMP": str(root),
                                                 "LOCALAPPDATA": str(root)}))
        self.dependencies = self.enterContext(patch("xytd_cam.modules.output_drl.check_drl_dependencies",
                                                    return_value=None))
        self.genesis = _DoubleSided()
        self.service = OutputDrlService(self.genesis, _JOB, "pnl")
        self.target = root / "output"
        self.request = OutputDrlRequest(_JOB, "pnl", str(self.target), ("f01",), machine=MACHINE)

    def test_missing_optimizer_report_blocks_before_deduplication(self):
        self.genesis.skip = "license"
        self._before_cleanup("drlopti")

    def test_missing_hook_receipts_and_changed_nc_job_reject_even_matching_bytes(self):
        self.target.mkdir()
        previous = self.target / "2S12345A0-S F01_.DRL"
        previous.write_bytes(_OLD_DRL)
        for skip, wrong_job, detail in (("set_table", False, "回执"), ("out_file", False, "回执"),
                                         ("single", False, "回执"), ("last", False, "回执"),
                                         ("reordered", False, "回执"),
                                         ("", True, "当前 NC 工单")):
            with self.subTest(skip=skip, wrong_job=wrong_job):
                self.genesis.skip, self.genesis.wrong_job = skip, wrong_job
                result = self.service.run(self.request)
                self.assertFalse(result.ok, result.message)
                self.assertIn(detail, result.message)
                self.assertTrue(result.requires_refresh)
                self.assertEqual(previous.read_bytes(), _OLD_DRL)
                self.assertEqual(result.exported_files, ())
                self.assertFalse(list(self.target.parent.glob("xytd_excellon*")))

    def test_unknown_job_uses_normal_service_and_both_units_without_lt(self):
        self.assertEqual(OutputDrlRequest(_JOB, "pnl", "", ("f01",)).machine, "lt_excellon")
        self.assertEqual(self.service.load_context().default_machine, "lt_excellon")
        result = self.service.run(self.request)
        self.assertTrue(result.ok, result.message)
        self.dependencies.assert_called_once_with("xytd_excellon")
        self.assertEqual((self.target / "2S12345A0-S F01_.DRL").read_bytes(), _DRL)
        commands = self.genesis.calls.com.call_args_list
        self.assertEqual([c.kwargs["machine"] for c in commands if c.args[0] == "ncd_set_machine"], [MACHINE])
        self.assertEqual([c.args[0] for c in commands].count("ncd_get_current"), 3)
        self.assertEqual(self.genesis.drill_events(), [
            ("chklist_run", _JOB, "edit", ("f01",)), ("chklist_run", _JOB, "pnl", ("f01",)),
            ("flatten_layer", _JOB, "pnl", "f01"),
        ])
        queries = self.genesis.calls.do_info_text.call_args_list
        self.assertIn(call(f"-t layer -e {_JOB}/pnl/f01 -d TOOL -o break_sr", units="mm"), queries)
        self.assertIn(call(f"-t layer -e {_JOB}/pnl/f01_ -d TOOL -o break_sr", units="mm"), queries)
        for units in ("mm", "inch"):
            self.assertIn(call(f"-t layer -e {_JOB}/pnl/f01_ -d FEATURES", units=units), queries)

    def test_five_decimal_registration_board_shortcut_and_auto_sort(self):
        self.genesis.output = _DRL.replace(b"Y2.000", b"Y2.001")
        result = self.service.run(replace(self.request, x_scale=1.00001, y_scale=1.0003, auto_sort=True,
                                          board_layers=("f01",)))
        self.assertTrue(result.ok, result.message)
        reg, = [c.kwargs for c in self.genesis.calls.com.call_args_list if c.args[0] == "ncd_register"]
        self.assertEqual((reg["xscale"], reg["yscale"]), ("1.00001", "1.0003"))
        self.assertEqual(len(result.sorted_paths), 1)
        self.assertEqual(Path(result.sorted_paths[0]).read_bytes(), self.genesis.output)

    def test_production_job_without_side_values_uses_confirmed_copper_names(self):
        for job in ("2P56789A0", "2p56789a0-s"):
            with self.subTest(job=job):
                self.genesis.live = (job, "pnl")
                self.genesis.metadata.update(gtl=("board", "signal", ""), gbl=("board", "mixed", "none"))
                request = replace(self.request, job=job)
                service = OutputDrlService(self.genesis, job, "pnl")
                result = service.run(request)
                self.assertTrue(result.ok, result.message)
                self.assertEqual((self.target / f"{job.upper()} F01_.DRL").read_bytes(), _DRL)

    def test_frl_must_still_be_empty_after_cleanup(self):
        name = "fr4-2-frl"
        self.genesis.layers.add(name)
        self.genesis.metadata[name] = ("board", "drill", "none")
        empty = "xytd_cam.modules.output_drl_checks._empty"
        with patch(empty, return_value=False):
            self._before_cleanup("BOARD")
        with patch(empty, side_effect=(True, False)) as reads:
            result = self.service.run(self.request)
        self.assertEqual(reads.call_count, 2)
        self.assertFalse(result.ok)
        self.assertIn("BOARD", result.message)
        self.assertFalse(any(self.target.rglob("*.DRL")))

    def test_only_evidenced_empty_frl_can_coexist(self):
        name = "fr4-5-frl"
        self.genesis.layers.add(name)
        self.genesis.metadata[name] = ("board", "drill", "none")
        real = self.genesis.do_info_text
        columns = "num count shape type type2 min_tol max_tol finish_size drill_size bit slot_len user_des"
        queries = []

        def read(args, units="mm"):
            if f"/pnl/{name} " in args:
                queries.append(args.split(" -d ")[1])
                if " TOOL " in args:
                    return "".join(f"set gTOOL{field}=()\n" for field in columns.split())
                return f"### Layer - {name} features data ###\n"
            return real(args, units=units)

        with patch.object(self.genesis, "do_info_text", read):
            result = self.service.run(self.request)
        self.assertTrue(result.ok, result.message)
        self.assertEqual(queries, ["TOOL -o break_sr", "FEATURES -o break_sr"] * 2)

    def test_known_auxiliary_board_drills_cannot_be_cleaned_or_exported(self):
        extra = ("fr4-1-2-f01", "fr4-t-f01", "fr4-b-f01", "fr4-f01", "f02-jg")
        self.genesis.layers.update(extra)
        self.genesis.metadata.update({name: ("board", "drill", "none") for name in extra})
        for name in extra:
            self._before_cleanup("pnl/f01", layers=(name,))
            self._before_cleanup("pnl/f01", layers=("f01", name))
        result = self.service.run(self.request)
        self.assertTrue(result.ok, result.message)
        self.assertEqual(result.exported_files, ("2S12345A0-S F01_.DRL",))
        self.assertTrue(self.genesis.layers.issuperset(extra))
        self.assertEqual(self.genesis.drill_events(), [
            ("chklist_run", _JOB, "edit", ("f01",)), ("chklist_run", _JOB, "pnl", ("f01",)),
            ("flatten_layer", _JOB, "pnl", "f01"),
        ])

    def _before_cleanup(self, text, *, refresh=False, **changes):
        result = self.service.run(replace(self.request, **changes))
        self.assertFalse(result.ok, result.message)
        self.assertIn(text, result.message)
        self.assertIs(result.requires_refresh, refresh)
        self.assertFalse(self.genesis.drill_events())
        self.assertFalse(any(self.target.rglob("*.DRL")))
        return result.message

    def test_scope_and_manual_omissions_cannot_select_unqualified_layer(self):
        for job in ("1s12345a0", "4s12345a0", "test2s12345", "2s"):
            with self.subTest(job=job):
                self._before_cleanup("2S", job=job)
        self._before_cleanup("pnl/f01", step="edit")
        self._before_cleanup("pnl/f01", layers=("f02",))
        self._before_cleanup("pnl/f01", layers=("f01", "f02"))
        self._before_cleanup("0°", mirror=True)
        self._before_cleanup("0°", angle=90)
        self._before_cleanup("五位", x_scale=1.000001)
        self._before_cleanup("涨缩系数", y_scale=1.5)
        self._before_cleanup("归属", board_layers=("f01", "f02"), manual_omissions=("f02",))
        self.genesis.metadata["f02"] = ("board", "drill", "none")
        self._before_cleanup("BOARD", board_layers=("f01", "f02"), manual_omissions=("f02",))

    def test_manual_selection_reads_fresh_board_and_layer_metadata(self):
        for name, metadata, reason in (
                ("f01", ("misc", "drill", "none"), "BOARD"),
                ("f01", ("board", "signal", "top"), "BOARD"),
                ("f02", ("board", "drill", "none"), "BOARD"),
                ("f02", ("board", "signal", "inner"), "双面板"),
                ("f02", ("board", "power_ground", "inner"), "电源地"),
                ("f02", ("board", "", "none"), "归属"),
                ("f02", ("", "mixed", "none"), "归属"),
                ("gbl", ("misc", "signal", "bottom"), "双面板"),
                ("gtl", ("board", "signal", "bottom"), "冲突")):
            with self.subTest(metadata=metadata), patch.dict(self.genesis.metadata, {name: metadata}):
                self._before_cleanup(reason)

    def test_recheck_after_cleanup_catches_matrix_change(self):
        execute = self.genesis.com

        def changed(command, **kwargs):
            if command == "chklist_run":
                self.genesis.metadata["f01"] = ("misc", "drill", "none")
            return execute(command, **kwargs)

        with patch.object(self.genesis, "com", changed):
            result = self.service.run(self.request)
        self.assertTrue(result.requires_refresh, result.message)
        self.assertIn("BOARD", result.message)
        self.assertFalse(any(c.args[0] == "flatten_layer" for c in self.genesis.calls.com.call_args_list))

    def test_live_page_origin_and_invalid_process_are_checked_before_cleanup(self):
        self.genesis.live = ("other", "pnl")
        self._before_cleanup(f"未确认当前编辑页，期望 {_JOB}，实际 other/pnl", refresh=True)
        self.genesis.live = (_JOB, "pnl")
        with patch.dict(self.genesis.profile, gPROF_LIMITSxmin="0.002"):
            key = review_id(self._before_cleanup("XYTD 拼板"))
            self.assertIn("XYTD 拼板", load_review(key, recheck=True).text)
        self.genesis.source_tools = self.genesis.source_tools.replace("plated", "unknown")
        key = review_id(self._before_cleanup("TOOL"))
        self.assertEqual(load_review(key, recheck=True).level, "review")

    def test_unverified_fractional_drill_sizes_are_refused_before_cleanup(self):
        for raw in ("199.9", "250.14", "300.13", "150.12", "500.13", "2000.2", "201.5"):
            with self.subTest(raw=raw), patch.object(
                    self.genesis, "source_tools", self.genesis.source_tools.replace("drill_size=(201 ", f"drill_size=({raw} ")):
                message = self._before_cleanup("未验证的小数刀径")
                replay = load_review(review_id(message), recheck=True)
                self.assertEqual(replay.level, "review")
                self.assertIn(f"实际钻径 {raw}", replay.text)

    def test_fractional_source_checks_preserve_specific_conversion_candidates(self):
        source = self.genesis.source_tools
        for raw in ("299.98", "201.01"):
            check_xytd_tools(source.replace("drill_size=(201 ", f"drill_size=({raw} "))
        check_xytd_tools(source.replace("1000 1000)", "1000 1299.97)"))
        for slot in ("501.88", "502.13", "1299.96"):
            with self.subTest(slot=slot), self.assertRaisesRegex(ValueError, "未验证的小数刀径"):
                check_xytd_tools(source.replace("1000 1000)", f"1000 {slot})"))

    def test_nonstandard_source_tools_block_before_cleanup_and_replay(self):
        for before, after in (("standard", "press_fit"), ("standard", "laser"),
                              ("standard", "photo"), ("hole", "unknown"), ("min_tol=(0", "min_tol=(1")):
            with self.subTest(after=after), patch.object(
                    self.genesis, "source_tools", self.genesis.source_tools.replace(before, after, 1)):
                key = review_id(self._before_cleanup("TOOL"))
                self.assertEqual(load_review(key, recheck=True).level, "review")
                self.assertIn("TOOL 第 1 行", load_review(key, recheck=True).text)

    def test_nonstandard_flattened_tool_cannot_be_merged_at_nc(self):
        read = self.genesis.do_info_text

        def nonstandard(query, units):
            result = read(query, units)
            if "f01_ -d TOOL" in query:
                return result.replace("standard", "press_fit", 1)
            return result

        with patch.object(self.genesis, "do_info_text", nonstandard):
            result = self.service.run(self.request)
        self.assertFalse(result.ok)
        self.assertIn("TOOL 第 1 行", result.message)
        self.assertTrue(result.requires_refresh)
        self.assertFalse(any(c.args[0] == "ncd_set_machine" for c in self.genesis.calls.com.call_args_list))
        self.assertNotIn("f01_", self.genesis.layers)
        self.assertFalse(any(self.target.rglob("*.DRL")))

    def test_missing_inch_features_does_not_fall_back_to_metric_only(self):
        read = self.genesis.do_info_text

        def missing(query, units):
            return "" if units == "inch" else read(query, units)

        with patch.object(self.genesis, "do_info_text", missing):
            result = self.service.run(self.request)
        self.assertFalse(result.ok)
        self.assertIn("缺少英寸", result.message)
        self.assertFalse(any(c.args[0] == "ncd_set_machine" for c in self.genesis.calls.com.call_args_list))
        self.assertFalse(any(self.target.rglob("*.DRL")))

    def test_xytd_mixed_slot_and_round_require_flat_tool_groups(self):
        self.target.mkdir()
        previous = self.target / "2S12345A0-S F01_.DRL"
        previous.write_bytes(_OLD_DRL)
        base = self.genesis.source_tools
        for old, new in (("1000 1000)", "1000 1002)"), ("1000 1000)", "1000 999)"),
                         ("1000 1000)", "999.99 1000)"), ("1 1 1 1)", "1 1 1 2)"),
                         ("plated plated)", "plated non_plated)")):
            altered = base.replace(old, new, 1)
            with self.subTest(new=new), patch.object(self.genesis, "source_tools", altered):
                self.assertNotEqual(base, altered)
                result = self.service.run(self.request)
                self.assertFalse(result.ok, result.message)
                self.assertIn("展平 TOOL", result.message)
                self.assertEqual(previous.read_bytes(), _OLD_DRL)
                self.assertIn("展平 TOOL", load_review(review_id(result.message), recheck=True).text)

    def test_zero_slot_tool_stops_before_cleanup(self):
        self.genesis.source_tools = self.genesis.source_tools.replace("1000 1000)", "1000 0)")
        self._before_cleanup("TOOL")

    def test_wrong_tool_position_tail_or_slot_preserves_original_and_replays(self):
        self.target.mkdir()
        previous = self.target / "2S12345A0-S F01_.DRL"
        previous.write_bytes(_OLD_DRL)
        for data in (_DRL.replace(b"T03C1.000", b"T03C1.001"), _DRL.replace(_TAIL, b""),
                     _DRL.replace(_SLOT + _TAIL, _TAIL + _SLOT),
                     _DRL.replace(_SLOT, b"X3.000Y2.000G85X1.000Y2.000\n"),
                     _DRL.replace(b"X3.000", b"X3.001")):
            with self.subTest(data=data):
                self.genesis.output = data
                result = self.service.run(self.request)
                self.assertFalse(result.ok, result.message)
                self.assertEqual(previous.read_bytes(), _OLD_DRL)
                key = review_id(result.message)
                self.assertEqual(load_review(key).level, "error")
                self.assertEqual(load_review(key, recheck=True).level, "error")

    def test_replay_requires_same_scope_and_imperial_evidence(self):
        self.genesis.output = _DRL.replace(b"X3.000", b"X3.001")
        key = review_id(self.service.run(self.request).message)
        _, batch, rows, text = read_review(key)
        self.assertTrue(rows[0].inch_features)
        rows[0].inch_features = None
        rows[0].data = _DRL
        incomplete = store_review(batch, rows, text, self.target)
        self.assertIn("缺少完整", load_review(incomplete, recheck=True).text)
        for update in (dict(machine=MACHINE.upper()), dict(step="edit"), dict(job="4s12345a0"), dict(mirror=True)):
            with self.subTest(update=update):
                with self.assertRaises(ValueError):
                    store_review({**batch, **update}, rows, text, self.target)

    def test_matching_source_and_product_cannot_release_coincident_drills(self):
        self.genesis.features = self.genesis.source_features = _FEATURES.replace("#P 0 1 ", "#P 1 1 ")
        self.genesis.output = _DRL.replace(b"X0.000Y1.000", b"X1.000Y1.000")
        result = self.service.run(self.request)
        self.assertFalse(result.ok)
        self.assertIn("同位重孔", result.message)
        replay = load_review(review_id(result.message), recheck=True)
        self.assertEqual(replay.level, "error")
        self.assertIn("同位重孔", replay.text)
        self.assertFalse(any(self.target.rglob("*.DRL")))

    def test_repeated_drilling_and_reversed_duplicate_slot_are_rejected(self):
        for data in (_DRL.replace(_TAIL, _TAIL * 2),
                     _DRL.replace(_SLOT, _SLOT + b"X3.000Y2.000G85X1.000Y2.000\n")):
            with self.subTest(data=data), self.assertRaisesRegex(ValueError, "同位重孔或重槽"):
                check_xytd_output(parse_drl(data), None)

    def test_same_geometry_still_requires_xytd_bytes_and_tool_order(self):
        first = b"T01\nX1.000Y1.000\n"
        second = b"T02\nX0.000Y1.000\n"
        first_decl = b"T01C0.201\r\n"
        second_decl = b"T02C2.010\r\n"
        for data, reason in (
                (_DRL.replace(first + second, second + first), "刀段"),
                (_DRL.replace(first_decl + second_decl, second_decl + first_decl), "刀序"),
                (_DRL.replace(b"T02C2.010", b"T02C02.010"), "声明格式"),
                (_DRL.replace(b"\r\n", b"\n"), "换行"),
                (_DRL.replace(_SLOT, _SLOT[:-1] + b"\r\n"), "换行"),
                (_DRL.rstrip(), "换行")):
            with self.subTest(data=data):
                self.genesis.output = data
                result = self.service.run(self.request)
                self.assertFalse(result.ok, result.message)
                key = review_id(result.message)
                self.assertIn(reason, result.message)
                self.assertEqual(load_review(key).level, "error")
                replay = load_review(key, recheck=True)
                self.assertEqual(replay.level, "error")
                self.assertIn(reason, replay.text)
                self.assertFalse(any(self.target.rglob("*.DRL")))
