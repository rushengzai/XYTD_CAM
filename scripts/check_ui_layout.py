"""离线展示预览窗，检查逻辑工作区、交互控件、状态更新与颜色基线。"""

from __future__ import annotations

import argparse
from contextlib import contextmanager
from itertools import combinations
import json
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile
from unittest.mock import patch
from uuid import uuid4

if __package__:
    from .release_ui_guardrails import HEX, token_warnings
else:
    from release_ui_guardrails import HEX, token_warnings


ROOT = Path(__file__).resolve().parents[1]
UI = ROOT / "src" / "xytd_cam" / "ui"
TOOLS = ("line_check", "impedance_adjust", "makedwg", "output_drl", "output_gerber", "drill_resize", "fengbian_pnl")


def _luminance(color: str) -> float:
    if not HEX.fullmatch(color):
        raise ValueError(f"颜色必须是 #RGB 或 #RRGGBB 格式，收到 {color!r}")
    digits = color[1:]
    if len(digits) == 3:
        digits = "".join(c * 2 for c in digits)
    channels = [v / 255 for v in bytes.fromhex(digits)]
    linear = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
    return sum(c * weight for c, weight in zip(linear, (0.2126, 0.7152, 0.0722)))


def contrast_ratio(foreground: str, background: str) -> float:
    low, high = sorted((_luminance(foreground), _luminance(background)))
    return (high + 0.05) / (low + 0.05)


def meets_contrast(foreground: str, background: str, *, large_text: bool = False) -> bool:
    return contrast_ratio(foreground, background) >= (3.0 if large_text else 4.5)


def _label(control) -> str:
    name = control.objectName() or getattr(control, "text", lambda: "")()[:30]
    return f"{type(control).__name__}({name}){control.geometry().getRect()}"


def geometry_errors(window, area) -> list[str]:
    from PyQt5.QtWidgets import QComboBox, QLineEdit, QPushButton
    from xytd_cam.ui.widgets.choice_controls import SegmentedControl

    errors = []
    frame = window.frameGeometry()
    if not window.isVisible() or window.size().isEmpty() or not area.contains(frame):
        errors.append(f"窗体未展示、尺寸无效或超出可用区，外框 {frame.getRect()}")
    groups = {}
    for control in window.findChildren((QPushButton, QLineEdit, QComboBox, SegmentedControl)):
        if not control.isVisible():
            continue
        parent = control.parentWidget()
        rect = control.geometry()
        if rect.isEmpty():
            errors.append(f"控件尺寸无效 {_label(control)}")
        elif not parent.rect().adjusted(-2, -2, 2, 2).contains(rect):
            errors.append(f"控件超出父容器 {_label(control)}，父容器 {parent.rect().getRect()}")
        groups.setdefault(parent, []).append(control)
    for group in groups.values():
        for left, right in combinations(group, 2):
            overlap = left.geometry().intersected(right.geometry())
            smaller = min(c.width() * c.height() for c in (left, right))
            if overlap.width() * overlap.height() * 4 > smaller:
                errors.append(f"同级控件重叠超过 25% {_label(left)} 与 {_label(right)}")
    return errors


def shrank(before, minimum, after) -> bool:
    return any(start - end > 20 and end < floor
               for start, floor, end in zip(before, minimum, after))


@contextmanager
def isolated_prefs(*, screenshots=False):
    # 继承临时目录的权限，兼容限制创建私有 ACL 的 Windows 沙箱。
    folder = Path(tempfile.gettempdir()) / f"xytd-layout-{uuid4().hex}"
    folder.mkdir()
    try:
        with patch.dict(os.environ, {
            # Windows 的 offscreen 插件可能缺少中文字形。截图仍由 WA_DontShowOnScreen 隔离。
            "QT_QPA_PLATFORM": os.environ.get("QT_QPA_PLATFORM") or (
                "windows" if screenshots and os.name == "nt" else "offscreen"
            ),
            "XYTD_THEME_PREFS_PATH": str(folder / "dock_prefs.json"),
            "XYTD_EXPORT_STATE_PATH": str(folder / "export_dir_state.json"),
        }):
            yield folder
    finally:
        shutil.rmtree(folder)


def _update(window, tool):
    message = "预览检查完成，请核对结果"
    if tool == "dock":
        window._show_feedback(message, is_error=False)
    elif tool == "impedance_adjust":
        window.width_edit.setText("55")
        window.gap_edit.setText("95")
        window.btn_ok.click()
        _settle(window)
        if not window.btn_locate.isVisible() or not window.btn_locate.isEnabled():
            raise RuntimeError("调整后未显示异常位置入口")
    elif tool in ("output_drl", "output_gerber"):
        window.show_result_banner(message, "")
    elif tool.startswith("fengbian_"):
        window.btn_refresh.click()
        _settle(window)
        if not window.btn_ok.isVisible() or not window.btn_ok.isEnabled():
            raise RuntimeError("补齐图层并刷新后未恢复封边操作")
        if tool == "fengbian_vent_pnl":
            window.layer_rows["t"].checkbox.setChecked(True)
        elif tool == "fengbian_complex":
            window.layer_rows["t"].style_control.setCurrentData("vent", animate=False)
    else:
        window.status_label.setText(message)


def _settle(window):
    from PyQt5.QtTest import QTest

    if hasattr(window, "wait_for_idle") and not window.wait_for_idle():
        raise RuntimeError("等待预览窗口空闲超时")
    QTest.qWait(30)


def _save_screenshot(window, path):
    from PyQt5.QtCore import QBuffer, QIODevice

    buffer = QBuffer()
    if not buffer.open(QIODevice.WriteOnly) or not window.grab().save(buffer, "PNG"):
        raise OSError(f"截图编码失败 {path}")
    try:
        with path.open("xb") as stream:
            stream.write(buffer.data())
    except FileExistsError as exc:
        raise ValueError(f"截图已存在，请指定新的输出目录 {path}") from exc


def _inspect(report, window, tool, area, theme, output):
    name = type(window).__name__
    viewport = f"{area.width()}x{area.height()}"
    # 多个工具复用同一窗体类，扩展巡检时区分截图和错误，保留默认文件名。
    identifier = name if tool == "dock" or tool in TOOLS else f"{name}-{tool}"
    key = f"{identifier}-{theme}-{viewport}"
    before = window.width(), window.height()
    minimum = window.minimumWidth(), window.minimumHeight()
    for stage in ("初始", "更新后"):
        if stage == "更新后":
            _update(window, tool)
            _settle(window)
        report["violations"].extend(f"{key} {stage} {error}" for error in geometry_errors(window, area))
    after = window.width(), window.height()
    if shrank(before, minimum, after):
        report["violations"].append(f"{key} 更新后异常缩水 {before} → {after}，初始下限 {minimum}")
    report["checked_windows"].append({"window": name, "viewport": viewport, "theme": theme,
                                      "before": before, "minimum": minimum, "after": after})
    if output is not None:
        path = output / f"{key}.png"
        _save_screenshot(window, path)
        report["screenshots"].append(str(path))


def _preview_window(services, tool):
    from xytd_cam.contracts import COPPER_TOOLS, GEOMETRY_TOOLS, OPERATION_TOOLS
    from xytd_cam.ui.dock.dock_window import _default_window_factory

    service = services.create_tool_service(tool)
    factory = _default_window_factory(tool)
    if tool.startswith("fengbian_"):
        from xytd_cam.ui.previews.preview import _PreviewFengbianService

        # 工作台预览初始缺 l2，刷新模拟补齐，截图留存可操作态。
        context = service.load_context()
        return factory(_PreviewFengbianService(context.mode), context)
    options = {}
    if tool in GEOMETRY_TOOLS or tool in OPERATION_TOOLS:
        options["action"] = tool
    elif tool == "analyze_width_spacing":
        options["origin"] = True
    elif tool in COPPER_TOOLS:
        options["tool_id"] = tool
    return factory(service, service.load_context(), **options)


def _dock_control_errors(dock, expected, pinned):
    from PyQt5.QtCore import QPoint, QRect

    shown = {key for key, button in dock._tool_buttons.items() if button.isVisible()}
    if shown != expected:
        yield f"磁贴不符，缺少 {sorted(expected - shown)}，多出 {sorted(shown - expected)}"
    if set(dock._pin_buttons) != set(pinned):
        yield "固定槽与常用项不一致"
    tiles = [dock._tool_buttons[key] for key in shown] + list(dock._pin_buttons.values())
    for tile in tiles:
        if tile._title_metrics().horizontalAdvance(tile.text()) > tile._text_rect.width():
            yield f"文字超出磁贴 {_label(tile)}"
    # 通用巡检只比较同级控件。跨容器额外检查单步胶囊、双行常用和左轨。
    bounds = []
    for button in [*tiles, *dock._stage_buttons.values()]:
        rect = QRect(button.mapTo(dock, QPoint()), button.size())
        if not button.isVisible() or rect.isEmpty():
            yield f"入口不可见 {_label(button)}"
        parent = button.parentWidget()
        while parent is not None:
            if not QRect(parent.mapTo(dock, QPoint()), parent.size()).contains(rect):
                yield f"入口遭裁切 {_label(button)}"
                break
            if parent is dock:
                break
            parent = parent.parentWidget()
        for previous, other in bounds:
            if rect.intersects(previous):
                yield f"入口重叠 {_label(button)} 与 {_label(other)}"
        bounds.append((rect, button))


def _inspect_dock_stages(report, dock, services, area, theme):
    tools = services.list_tools()
    original = dock._active_stage, dock._pinned_tools, dock._pinned_expanded
    try:
        for pinned in ([], [item.tool_id for item in tools[:8]]):
            dock._pinned_tools = pinned
            dock._pinned_expanded = bool(pinned)
            dock._refresh_pins()
            for group in services.list_groups():
                dock._select_stage(group)
                _settle(dock)
                key = f"DockWindow-{theme}-{area.height()}px {group} 固定 {len(pinned)} 项"
                expected = {item.tool_id for item in tools if item.group == group}
                errors = geometry_errors(dock, area)
                errors.extend(_dock_control_errors(dock, expected, pinned))
                report["violations"].extend(f"{key} {error}" for error in errors)
                if not errors:
                    report["proven"].append(f"{key} 的 {len(expected)} 项工具均完整显示")
    finally:
        group, dock._pinned_tools, dock._pinned_expanded = original
        dock._refresh_pins()
        dock._select_stage(group)
        _settle(dock)


def _check_viewport(report, app, area, theme, output, tools=TOOLS):
    from PyQt5.QtCore import QEvent, Qt
    from xytd_cam.ui.dock.dock_window import LINE_TOOLS, DockWindow
    from xytd_cam.ui.dock.line_check_placement import place_line_dialog, place_tool_dialog
    from xytd_cam.ui.previews.preview import _PreviewDockService

    services = _PreviewDockService()
    dock = DockWindow(services, preview_mode=True)
    try:
        dock.setAttribute(Qt.WA_DontShowOnScreen)
        dock.show()
        _settle(dock)
        _inspect(report, dock, "dock", area, theme, output)
        if area.height() >= 680:
            _inspect_dock_stages(report, dock, services, area, theme)
        for tool in tools:
            window = None
            try:
                window = _preview_window(services, tool)
                window.setAttribute(Qt.WA_DontShowOnScreen)
                window.show()
                place = place_line_dialog if tool in LINE_TOOLS else place_tool_dialog
                place(window, dock, app.primaryScreen(), window.pos())
                _settle(window)
                _inspect(report, window, tool, area, theme, output)
            except Exception as exc:
                report["violations"].append(f"{theme} {area.getRect()} {tool} 巡检失败 {exc}")
            finally:
                if window is not None:
                    window.close()
                    window.deleteLater()
                    app.sendPostedEvents(window, QEvent.DeferredDelete)
    finally:
        dock.close()
        dock.deleteLater()
        app.sendPostedEvents(dock, QEvent.DeferredDelete)


def check_layout(report, themes, viewports, output, tools=TOOLS):
    from PyQt5.QtCore import QRect
    from PyQt5.QtGui import QScreen
    from xytd_cam.ui.dock.dock_window import DockWindow
    from xytd_cam.ui.theme.liquid_theme import get_theme_manager
    from xytd_cam.ui.theme.tokens import COLORS
    from xytd_cam.ui.widgets.window_utils import ensure_qt_app

    if output is not None:
        output.mkdir(parents=True, exist_ok=True)
    app = ensure_qt_app()
    manager = get_theme_manager()
    original = manager.current_spec
    try:
        with (patch.object(DockWindow, "_refresh_connection_async"),
              patch("xytd_cam.ui.dock.dock_window.bring_to_front"),
              patch("xytd_cam.ui.widgets.base_dialog.bring_to_front"),
              patch("xytd_cam.ui.theme.window_effects._PERFORMANCE_MODE", True)):
            for theme in themes:
                manager.apply_theme(theme, persist=False)
                if manager.current_theme != theme:
                    raise RuntimeError(f"未能应用主题 {theme}")
                for text in ("text_primary", "text_secondary", "text_muted"):
                    for background in ("bg_surface", "bg_canvas", "bg_subtle"):
                        ratio = contrast_ratio(getattr(COLORS, text), getattr(COLORS, background))
                        bucket = "violations" if ratio < 4.5 else "proven"
                        report[bucket].append(f"{theme} {text} 与 {background} 对比度 {ratio:.2f}:1")
                for width, height in viewports:
                    area = QRect(0, 0, width, height)
                    with patch.object(QScreen, "availableGeometry", lambda screen: QRect(area)):
                        _check_viewport(report, app, area, theme, output, tools)
    finally:
        manager.apply_theme_spec(original, persist=False)


def _options(args):
    themes = [name.strip() for name in args.themes.split(",")]
    if not all(name in ("light", "dark") for name in themes):
        raise ValueError("主题仅支持 light 和 dark，请用逗号分隔")
    viewports = []
    for item in args.viewports.split(","):
        match = re.fullmatch(r"([1-9][0-9]*)[xX]([1-9][0-9]*)", item.strip())
        if not match:
            raise ValueError("视口格式应为正整数宽x高，例如 960x520")
        viewports.append(tuple(map(int, match.groups())))
    return list(dict.fromkeys(themes)), list(dict.fromkeys(viewports))


def _selected_tools(value):
    if value is None:
        return TOOLS
    from xytd_cam.ui.dock.dock_window import _WINDOW_FACTORY_SPECS
    from xytd_cam.ui.previews.preview import _PreviewDockService

    # 仅直接执行、没有业务窗体的工具（如 select_pad）无需预览。
    available = tuple(item.tool_id for item in _PreviewDockService().list_tools()
                      if item.tool_id in _WINDOW_FACTORY_SPECS)
    requested = available if value.strip() == "all" else tuple(part.strip() for part in value.split(","))
    if not requested or any(tool not in available for tool in requested):
        raise ValueError(f"请使用 all 或以逗号分隔的可预览工具 ID，可选 {', '.join(available)}")
    return tuple(dict.fromkeys(requested))


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--themes", default="light,dark")
    parser.add_argument("--viewports", default="1600x900,1280x680,960x520")
    parser.add_argument("--tools", help="all 或以逗号分隔的工具 ID，默认 " + ",".join(TOOLS))
    parser.add_argument("--strict-tokens", action="store_true")
    parser.add_argument("--dump-screenshots", type=Path)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    report = {"ok": False, "checked_windows": [], "proven": [],
              "skipped": ["真实 Genesis 连接、原生屏幕与人工视觉验收"],
              "violations": [], "token_warnings": [], "screenshots": []}
    try:
        themes, viewports = _options(args)
        report["token_warnings"] = token_warnings(UI)
        with isolated_prefs(screenshots=args.dump_screenshots is not None):
            check_layout(report, themes, viewports, args.dump_screenshots, _selected_tools(args.tools))
        count = len(report["checked_windows"])
        report["proven"].append(f"完成 {count} 个窗口组合的初始和更新后几何检查")
    except Exception as exc:
        report["violations"].append(f"巡检失败 {type(exc).__name__} {exc}")
    warnings = report["token_warnings"]
    report["ok"] = not report["violations"] and not (args.strict_tokens and warnings)
    if args.json:
        print(json.dumps(report, ensure_ascii=False))
    else:
        print(f"巡检{'通过' if report['ok'] else '失败'}，检查 {len(report['checked_windows'])} 个窗口组合，"
              f"硬编码颜色告警 {len(warnings)} 条，截图 {len(report['screenshots'])} 张。")
        for item in report["violations"]:
            print(item)
        if args.strict_tokens:
            for item in warnings:
                print(f"{item['file']}:{item['line']} 硬编码颜色 {item['color']}")
    return int(not report["ok"])


if __name__ == "__main__":
    sys.path.insert(0, str(ROOT / "src"))
    if not sys.stdout.isatty():
        sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
