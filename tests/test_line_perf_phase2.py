"""Phase 2 Shapely 2.x 适配与线检内存/CPU 治理回归测试。"""

from __future__ import annotations

import math
import time
import tracemalloc
import unittest
from unittest.mock import MagicMock, Mock, call, patch

if __package__:
    from .perf_worker import isolated_benchmark
else:
    from perf_worker import isolated_benchmark

import xytd_cam.modules.line_check.analysis as line_analysis
import xytd_cam.modules.line_check.geometry as line_geometry
from xytd_cam.modules.line_check.analysis import Inspection
from xytd_cam.modules.line_check.service import SPACING_CATEGORY_KEYS
from xytd_cam.modules.line_check.geometry import TOL, _resolution, build_layer
from xytd_cam.modules.line_check.spacing import analyze_spacing
from xytd_cam.modules.line_check.width import analyze_width
from xytd_cam.contracts import LayerMeta


def _make_dense_gtl() -> str:
    lines = []
    attr = " ;.net_name=NET_{:04d},.smd,.bga_pad_attr_0123456789abcdef"
    for i in range(80):
        y = (i * 0.22) / 25.4
        a = attr.format(i)
        lines.append(f"#P 0.000000 {y:.6f} r6 P 0{a}")
        lines.append(f"#P 0.800000 {y:.6f} r6 P 0{a}")
        lines.append(f"#L 0.000000 {y:.6f} 0.800000 {y:.6f} r4 P 0{a}")
    for i in range(40):
        r = (5.0 + i * 0.4) / 25.4
        cx, cy = 1.5, 0.5
        a1, a2 = 0.0, math.pi / 3
        x1, y1 = cx + r * math.cos(a1), cy + r * math.sin(a1)
        x2, y2 = cx + r * math.cos(a2), cy + r * math.sin(a2)
        lines.append(
            f"#A {x1:.8f} {y1:.8f} {x2:.8f} {y2:.8f} {cx:.8f} {cy:.8f} r4 P 0 N{attr.format(1000 + i)}"
        )
    for i in range(20):
        x = (i * 1.5) / 25.4
        lines.append(
            f"#P {x:.6f} -0.300000 rect44.291x39.37xr9.35 P 0 {(i * 15) % 360} N{attr.format(2000 + i)}"
        )
    # 临界间距 0.03998 mm（紧贴 0.040 mm 制程限）
    lines.append("#P 0.0 -0.8 s10 P 0 ;.net_name=CRIT_A")
    lines.append(f"#P {(0.254 + 0.03998) / 25.4:.15f} -0.8 s10 P 0 ;.net_name=CRIT_B")
    return "\n".join(lines)


def _make_inner_layer(seed: int) -> str:
    lines = []
    attr = f" ;.net_name=INNER_{seed}_SIG,.plane_attr_padding_0123456789abcdef0123456789"
    for i in range(60):
        y = (i * 0.3) / 25.4
        lines.append(f"#L 0 {y:.6f} 1.0 {y:.6f} r5 P 0{attr}")
    for i in range(30):
        r = (6.0 + i * 0.5) / 25.4
        cx, cy = 1.2, 0.2
        lines.append(
            f"#A {cx + r:.8f} {cy:.8f} {cx:.8f} {cy + r:.8f} {cx:.8f} {cy:.8f} r5 P 0 N{attr}"
        )
    for i in range(40):
        lines.append(f"#P {i * 0.04:.6f} -0.5 r16 P 0{attr}")
    return "\n".join(lines)


class LinePerfPhase2Tests(unittest.TestCase):
    def test_dense_limit_rechecks_do_not_rescan_the_layer_per_gap(self):
        # 0.2 mm 节距，前三排略低于 0.1 mm 门禁，后两排略高。
        text = "\n".join(
            f"#P {col * .2 / 25.4:.9f} {row / 25.4:.9f} rect{width}x12 P 0 0 N ;.net_name=N{row}_{col}"
            for row, width in enumerate([3.9378] * 3 + [3.9362] * 2) for col in range(40)
        )
        client = Mock()
        client.do_info.side_effect = [{"gPROF_LENGTH": "0"}, {"gROWname": ["gtl"], "gROWpolarity": ["positive"]}]
        client.do_info_text.return_value = text
        run = Inspection("j", "edit", ("gtl",), spacing_limit_mm=.1)
        vias = run.read(client, (LayerMeta("gtl", "board", "signal", "top"),))
        run.calculate(vias)
        self.assertGreater(len(line_analysis.decompress_feature_source(run._recheck_src["gtl"])), 8192)
        # 计数代替机器相关的耗时断言，包含窗口筛选和局部高精建铜的符号解析。
        dimensions = line_geometry._aperture_dimensions
        with patch.object(line_analysis, "decompress_feature_source", wraps=line_analysis.decompress_feature_source) as unpack, \
             patch.object(line_geometry, "_feature_blocks", wraps=line_geometry._feature_blocks) as scans, \
             patch.object(line_geometry, "_aperture_dimensions", wraps=dimensions) as parsed:
            report = run.result(dict(SPACING_CATEGORY_KEYS), "0.254")
        close = [f for f in report.findings if float(f.place.size_mm) < .11]
        self.assertEqual(len(close), 5 * 39)
        self.assertEqual(sum(f.kind == "limit" for f in close), 3 * 39)
        self.assertEqual(sum(f.kind == "spacing" for f in close), 2 * 39)
        for f in close:
            below = float(f.place.y) < 2.5
            self.assertEqual(f.kind, "limit" if below else "spacing")
            self.assertAlmostEqual(float(f.place.size_mm), .2 - (3.9378 if below else 3.9362) * .0254, places=7)
        self.assertEqual(run.errors, [])
        self.assertEqual(run._recheck_src, {})
        self.assertEqual(unpack.call_count, 1)
        self.assertLessEqual(scans.call_count, 2)
        self.assertLess(parsed.call_count, 20 * len(close))

    def test_sparse_limit_recheck_only_builds_local_geometry(self):
        local = "#P 0 0 s10 P 0\n#P .014 0 s10 P 0"
        remote = "\n".join(f"#P {i} 1 r10 P 0" for i in range(1, 601))
        run = Inspection("j", "edit", ("gtl",), spacing_limit_mm=.1016)
        run._recheck_src["gtl"] = line_geometry.compress_feature_source(local + "\n" + remote)
        run.findings.append(line_geometry.Finding("spacing", "p2p", "gtl", .1016, .1778, 0, span=.254))
        with patch.object(run, "_build", wraps=run._build) as build, \
             patch.object(line_geometry, "_aperture_dimensions", wraps=line_geometry._aperture_dimensions) as parsed, \
             patch.object(line_geometry, "STRtree", wraps=line_geometry.STRtree) as tree:
            run.reconcile()
        build.assert_called_once_with("gtl", tol=TOL / 16, raw_text=local)
        tree.assert_not_called()
        self.assertEqual(parsed.call_args_list.count(call("r10")), 1)
        self.assertEqual(run.findings[0].kind, "spacing")
        self.assertAlmostEqual(run.findings[0].value, .1016)

    def test_sparse_custom_circle_reuses_one_symbol_read_for_local_recheck(self):
        # 远处负片使图层进入分窗路径，不改变局部净距。每档精度仅构建一次同名轮廓。
        local = "#P 0 0 bigpad P 0\n#P .8015706 .0024592 bigpad P 0"
        text = local + "\n#P 2 2 s10 N 0" * 600
        symbol = "### Symbol - bigpad features data ###\n#P 0 0 r800 P 0"
        client = MagicMock()
        client.do_info.side_effect = [
            {"gPROF_LENGTH": "0"}, {"gROWname": ["gtl"], "gROWpolarity": ["positive"]},
        ]
        client.do_info_text.side_effect = [text, symbol]
        run = Inspection("j", "edit", ("gtl",), spacing_limit_mm=.040)
        with patch.object(line_analysis, "symbol_outline", wraps=line_analysis.symbol_outline) as outline:
            vias = run.read(client, (LayerMeta("gtl", "board", "signal", "top"),))
            self.assertGreater(len(line_geometry.decompress_feature_source(run._recheck_src["gtl"])),
                               line_geometry.WINDOW_SOURCE_LIMIT)
            run.calculate(vias)
            with patch.object(run, "_build", wraps=run._build) as build:
                run.reconcile()
            build.assert_called_once_with("gtl", tol=TOL / 16, raw_text=local)
        self.assertEqual(outline.call_args_list, [call("bigpad", symbol, TOL), call("bigpad", symbol, TOL / 16)])
        self.assertEqual(client.do_info_text.call_args_list, [
            call("-t layer -e j/edit/gtl -d FEATURES", units="inch"),
            call("-t symbol -e j/bigpad -d FEATURES", units="inch"),
        ])
        self.assertEqual(run.errors, [])
        self.assertEqual(run._recheck_src, {})
        self.assertEqual(len(run.findings), 1)
        self.assertIn(run.findings[0].kind, ("limit", "review"))

    def test_indexed_windows_keep_polarity_order_complete_surfaces_and_unknown_symbols(self):
        # 第一段负片面省略 SE，最后一段面显式结束。未知符号不能按中心点排除。
        local = [
            "#17 #P 0 0 s10 P 0",
            "#S N 0\n#OB 0 0 I\n#OS .01 0\n#OS .01 .01\n#OE",
            "#P 0 0 r3 P 0",
            "#A .01 0 0 .01 0 0 r2 P 0 N",
            "#P 4 4 custom_pad P 0",
            "#S P 0\n#OB .01 0 I\n#OC .01 0 0 0 Y\n#OE\n#SE",
        ]
        remote = ["#L 2 2 3 2 r5 P 0"] * 600
        text = "\n".join([*local[:2], *remote, *local[2:]])
        windows = line_geometry.FeatureWindows(text)
        for _ in range(2):
            self.assertEqual(windows.select(0, 0, .5), "\n".join(local))
        self.assertEqual(windows.select(60, 50.8, .5), "\n".join([*remote, local[4]]))
        self.assertEqual(windows.select(0, 0, .5), "\n".join(local))

    def test_read_releases_raw_text_immediately_and_rechecks_critical_limit(self):
        gtl_text = _make_dense_gtl()
        layers = (LayerMeta("gtl", "board", "signal", "top"),)
        matrix = {"gROWname": ["gtl"], "gROWpolarity": ["positive"]}
        client = Mock()
        client.do_info.side_effect = [{"gPROF_LENGTH": "0"}, matrix]
        client.do_info_text.return_value = gtl_text

        run = Inspection("perf", "edit", ("gtl",), spacing_limit_mm=0.040)
        vias = run.read(client, layers)
        self.assertEqual(run.raw, {}, "read() 构建完层后必须立即释放 self.raw 原始大文本")
        self.assertEqual(set(run.boards), {"gtl"})
        self.assertLess(len(run._recheck_src["gtl"]), len(gtl_text) // 4)

        run.calculate(vias)
        report = run.result(dict(SPACING_CATEGORY_KEYS), "0.254")
        self.assertEqual(run._recheck_src, {}, "reconcile() 完成后应清空压缩复算源缓存")
        self.assertIn("制程异常", report.states)
        self.assertAlmostEqual(float(report.spacing_place.size_mm), 0.03998, places=6)

    def test_single_layer_check_skips_unneeded_inner_layers(self):
        gtl_text = "#P 0 0 s20 P 0\n#P .024 0 s20 P 0"
        inner_texts = {f"l{k}": _make_inner_layer(k) for k in range(2, 6)}
        inner_texts["gbl"] = "#P .012 .028 rect50x12 P 0"
        all_texts = {"gtl": gtl_text, **inner_texts}
        copper_layers = [
            LayerMeta("gtl", "board", "signal", "top"),
            LayerMeta("l2", "board", "signal", "inner"),
            LayerMeta("l3", "board", "signal", "inner"),
            LayerMeta("l4", "board", "signal", "inner"),
            LayerMeta("l5", "board", "signal", "inner"),
            LayerMeta("gbl", "board", "signal", "bottom"),
        ]

        # 场景 1：无钻孔层 → 未选内层既不读也不建
        with self.subTest(case="no_drill"):
            matrix = {"gROWname": [m.name for m in copper_layers], "gROWpolarity": ["positive"] * 6}
            client = Mock()
            client.do_info.side_effect = [{"gPROF_LENGTH": "0"}, matrix]
            client.do_info_text.side_effect = lambda args, units="inch": all_texts[args.split()[3].rsplit("/", 1)[-1]]
            run = Inspection("j", "edit", ("gtl",))
            run.read(client, copper_layers)
            self.assertEqual(set(run.boards), {"gtl"})
            self.assertEqual(client.do_info_text.call_count, 1)
            self.assertEqual(run.raw, {})

        # 场景 2：盲埋孔仅连 l3-l4（不涉及 gtl）→ 未选内层全部跳过
        with self.subTest(case="unreachable_buried_via"):
            layers = copper_layers + [LayerMeta("f01", "board", "drill", "none")]
            matrix = {
                "gROWname": [m.name for m in layers],
                "gROWpolarity": ["positive"] * len(layers),
                "gROWdrill_start": [""] * 6 + ["l3"],
                "gROWdrill_end": [""] * 6 + ["l4"],
            }
            client = Mock()
            client.do_info.side_effect = [
                {"gPROF_LENGTH": "0"},
                matrix,
                {"gTOOLshape": ["hole"], "gTOOLtype": ["plated"], "gTOOLdrill_size": ["254"]},
            ]
            texts = {**all_texts, "f01": "#P 0 0 r10 P 0\n#P .1 0 r10 P 0"}
            client.do_info_text.side_effect = lambda args, units="inch": texts[args.split()[3].rsplit("/", 1)[-1]]
            run = Inspection("j", "edit", ("gtl",))
            run.read(client, layers)
            self.assertEqual(set(run.boards), {"gtl"})
            self.assertEqual(run.raw, {})

        # 场景 3：通孔仅在 gtl-gbl 有两孔桥接 → 仅按需构建 gtl 与 gbl，跳过 l2..l5
        with self.subTest(case="only_bridged_layers_built"):
            layers = [
                LayerMeta("gtl", "board", "signal", "top"),
                LayerMeta("gbl", "board", "signal", "bottom"),
                LayerMeta("l2", "board", "signal", "inner"),
                LayerMeta("l3", "board", "signal", "inner"),
                LayerMeta("f01", "board", "drill", "none"),
            ]
            matrix = {
                "gROWname": [m.name for m in layers],
                "gROWpolarity": ["positive"] * len(layers),
                "gROWdrill_start": [""] * 4 + ["gtl"],
                "gROWdrill_end": [""] * 4 + ["gbl"],
            }
            client = Mock()
            client.do_info.side_effect = [
                {"gPROF_LENGTH": "0"},
                matrix,
                {"gTOOLshape": ["slot", "hole"], "gTOOLtype": ["plated", "plated"], "gTOOLdrill_size": ["254", "406"]},
            ]
            texts = {
                **all_texts,
                "f01": "#P 0 .018 oval34x10 P 0 90 N\n#P .024 .015 r16 P 0",
            }
            client.do_info_text.side_effect = lambda args, units="inch": texts[args.split()[3].rsplit("/", 1)[-1]]
            run = Inspection("j", "edit", ("gtl",))
            vias = run.read(client, layers)
            self.assertEqual(set(run.boards), {"gtl", "gbl"})
            self.assertEqual(run.raw, {})
            run.calculate(vias)
            report = run.result(dict(SPACING_CATEGORY_KEYS), "0.254")
            self.assertEqual(report.findings, ())
            self.assertEqual(report.states, ("检查通过",))

    def test_two_tier_arc_precision_matches_full_precision_at_limit(self):
        self.assertLessEqual(_resolution(15.0, TOL), 256)
        self.assertGreater(_resolution(15.0, TOL / 16), 256)
        # 两条同心大圆弧（外半径 12 mm），间距分别在 0.040 mm 制程限两侧
        r_inner = 12.0
        w_mm = 0.2
        w_mil = w_mm / 0.0254
        for gap, expected_kind in ((0.03998, "limit"), (0.04005, "spacing")):
            with self.subTest(gap=gap):
                r_outer = r_inner + w_mm + gap
                ri, ro = r_inner / 25.4, r_outer / 25.4
                text = (
                    f"#A {ri:.12f} 0 0 {ri:.12f} 0 0 r{w_mil:.6f} P 0 N ;.net_name=A\n"
                    f"#A {ro:.12f} 0 0 {ro:.12f} 0 0 r{w_mil:.6f} P 0 N ;.net_name=B"
                )
                run = Inspection("j", "edit", ("gtl",), spacing_limit_mm=0.040)
                run.raw["gtl"] = text
                run.boards["gtl"] = run._build("gtl")
                self.assertGreater(run.boards["gtl"].arc_tol, TOL)
                run.calculate([])
                report = run.result(dict(SPACING_CATEGORY_KEYS), "0.254")
                l2l = [f for f in report.findings if f.category == "l2l"]
                self.assertGreaterEqual(len(l2l), 1)
                closest = min(l2l, key=lambda f: float(f.place.size_mm))
                self.assertEqual(closest.kind, expected_kind)
                self.assertAlmostEqual(float(closest.place.size_mm), gap, delta=2 * TOL)

    @isolated_benchmark
    def test_dense_board_performance_and_peak_memory_regression(self):
        gtl_text = _make_dense_gtl()
        inner_texts = {f"l{k}": _make_inner_layer(k) for k in range(2, 6)}
        inner_texts["gbl"] = _make_inner_layer(6)
        all_texts = {"gtl": gtl_text, **inner_texts}

        def fresh_input():
            layers = [LayerMeta("gtl", "board", "signal", "top")] + [
                LayerMeta(n, "board", "signal", "inner" if n != "gbl" else "bottom") for n in inner_texts
            ]
            matrix = {"gROWname": [m.name for m in layers], "gROWpolarity": ["positive"] * len(layers)}
            client = Mock()
            client.do_info.side_effect = [{"gPROF_LENGTH": "0"}, matrix]
            client.do_info_text.side_effect = lambda args, units="inch": all_texts[args.split()[3].rsplit("/", 1)[-1]]
            return client, layers

        def inspect(client, layers):
            run = Inspection("perf", "edit", ("gtl",), spacing_limit_mm=0.040)
            vias = run.read(client, layers)
            raw_after_read = sum(len(v) for v in run.raw.values() if isinstance(v, str))
            boards_after_read = len(run.boards)
            run.calculate(vias)
            report = run.result(dict(SPACING_CATEGORY_KEYS), "0.254")
            return raw_after_read, boards_after_read, report

        # 追踪分配会放大线距扫描的耗时。两轮只复用输入文本，均从创建 Inspection 测到生成报告。
        self.assertFalse(tracemalloc.is_tracing(), "计时前已有内存追踪")
        client, layers = fresh_input()
        t0 = time.perf_counter()
        timed_result = inspect(client, layers)
        elapsed_ms = (time.perf_counter() - t0) * 1000

        client, layers = fresh_input()
        tracemalloc.start()
        try:
            traced_result = inspect(client, layers)
            _, peak_bytes = tracemalloc.get_traced_memory()
        finally:
            tracemalloc.stop()

        self.assertGreater(peak_bytes, 0)
        self.assertEqual(timed_result, traced_result)
        raw_after_read, boards_after_read, report = timed_result
        self.assertEqual(raw_after_read, 0)
        self.assertEqual(boards_after_read, 1)
        self.assertEqual(report.min_width, "0.102")
        self.assertEqual(report.min_spacing, "0.040")
        self.assertAlmostEqual(float(report.spacing_place.size_mm), 0.03998, places=6)
        self.assertLess(elapsed_ms, 8000.0, f"高密 6 层板单层检查耗时过长：{elapsed_ms:.1f} ms")
        self.assertLess(peak_bytes / 1048576, 20.0, f"峰值内存超预期：{peak_bytes / 1048576:.2f} MB")

        # 核对单层高密计算结果与全精度（TOL/16 上限）一致
        board = build_layer("gtl", gtl_text)
        widths, grid, w_err = analyze_width(board)
        gaps, s_err = analyze_spacing({"gtl": board}, ("gtl",), {"gtl": grid}, [], spacing_limit_mm=0.040)
        self.assertEqual(w_err, [])
        self.assertAlmostEqual(min(f.value for f in widths if f.kind == "width"), 0.1016, places=6)
        self.assertAlmostEqual(min(f.value for f in gaps if f.kind in ("spacing", "limit")), 0.03998, delta=TOL)


if __name__ == "__main__":
    unittest.main()
