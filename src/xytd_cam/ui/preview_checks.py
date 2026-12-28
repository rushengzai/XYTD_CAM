"""Preview checks."""

from __future__ import annotations

import sys
import time
from pathlib import Path
from typing import List, Optional, Tuple
from xytd_cam.modules.slot_add_one_plan import plan_increment
from .contracts import (
    DeleteDupHoleContext, DeleteDupHoleRequest, DeleteDupHoleResult, InstallerContext, InstallRequest,
    InstallResult, LayerMeta, line_check_level, LineCheckContext, LineCheckLocateRequest,
    LineCheckLocateResult, LineCheckPlace, LineCheckRequest, LineCheckResult, LineFinding, OriginContext,
    OriginResult, RecorderContext, RecorderExportRequest, RecorderExportResult, RecorderNote,
    RecorderSnapshot, SlotAddOneContext, SlotAddOneRequest, SlotAddOneResult, SlotLayerInfo, SlotTool,
)
from .tokens import APP_VERSION


class _PreviewSlotAddOneService:
    """无 Genesis 环境下的槽刀 +2μm 预览服务。"""

    def __init__(self) -> None:
        self._slot_sizes = {}

    def load_context(self, step: Optional[str] = None) -> SlotAddOneContext:
        target_step = (step or "edit").strip() or "edit"
        layers = (SlotLayerInfo("f01", 3, 1), SlotLayerInfo("1.txt", 1, 0), SlotLayerInfo("pth", 2, 0))
        tables = tuple((info.name, self.load_tools("2P43217A0", target_step, info.name)) for info in layers)
        return SlotAddOneContext(
            "2P43217A0",
            target_step,
            ("edit", "set", "pnl"),
            layers,
            ("f01",),
            tools_by_layer=tables,
        )

    def load_tools(self, job: str, step: str, layer: str) -> Tuple[SlotTool, ...]:
        if layer == "f01":
            tools = (
                SlotTool(1, "hole", 200, 200),
                SlotTool(2, "hole", 0, 2000),
                SlotTool(3, "slot", 500, self._slot_sizes.get(step, 500)),
            )
        elif layer == "1.txt":
            tools = (SlotTool(1, "hole", 0, 200),)
        else:
            tools = (SlotTool(1, "hole", 300, 300), SlotTool(2, "hole", 0, 1000))
        planned, _ = plan_increment(tools)
        return planned

    def apply(self, request: SlotAddOneRequest, *, preview=None) -> SlotAddOneResult:
        if "f01" not in request.layers:
            return SlotAddOneResult(False, request.step, message="所选层没有槽孔刀。")
        slot = self.load_tools(request.job, request.step, "f01")[-1]
        self._slot_sizes[request.step] = slot.new_drill_size_um
        details = (f"f01 刀3：{slot.drill_size_um} → {slot.new_drill_size_um} µm",)
        return SlotAddOneResult(
            ok=True,
            step=request.step,
            layers=("f01",),
            skipped=tuple(layer for layer in request.layers if layer != "f01"),
            changed=len(details),
            details=details,
            message=f"离线预览 {request.step}：{details[0]}",
        )


class _PreviewDeleteDupHoleService:
    """无 Genesis 环境下的删除重孔预览服务。"""

    def load_context(self, step: Optional[str] = None) -> DeleteDupHoleContext:
        return DeleteDupHoleContext(
            "2P43217A0",
            (step or "edit").strip() or "edit",
            ("orig", "edit", "set", "pnl"),
            ("1.txt", "f01"),
        )

    def run(self, request: DeleteDupHoleRequest) -> DeleteDupHoleResult:
        return DeleteDupHoleResult(
            ok=True,
            step=request.step,
            layers=tuple(request.layers),
            message=f"{request.step}：{'、'.join(request.layers)} 已执行删除重孔（Duplicate）",
        )


class _PreviewLineCheckService:
    """无 Genesis 环境下的单片线宽线距预览服务。"""

    def __init__(self, default_step="edit"):
        self.default_step = default_step

    def load_context(self, step: Optional[str] = None) -> LineCheckContext:
        return LineCheckContext(
            "2P43217A0",
            (step or self.default_step).strip() or self.default_step,
            ("orig", "edit", "set", "pnl"),
            ("GTL", "GBL", "L2", "L3", "L4", "L5", "L6", "L7", "L8", "L9", "L10", "L11"),
        )

    def run(self, request: LineCheckRequest) -> LineCheckResult:
        def sample(kind, category, value, x, y, note="", layer="gtl"):
            half = float(value) / 2 if float(value) > 0 else 0.0
            cx, cy = float(x), float(y)
            ends = (f"{cx - half:.7f}", f"{cy:.7f}", f"{cx + half:.7f}", f"{cy:.7f}") if half > 0 else ("", "", "", "")
            place = LineCheckPlace(category, layer, x, y, 0, request.job, request.step, value, "0.8", *ends)
            return LineFinding(kind, category, place, "自主几何", note)

        limit = request.spacing_limit_mm

        def spacing_kind(value: str, same: bool = False) -> str:
            if limit is not None and float(value) < limit:
                return "same_limit" if same else "limit"
            return "same" if same else "spacing"

        findings = [
            sample(spacing_kind("0.032"), "p2p", "0.032", "7.1182", "5.1040"),
            sample(spacing_kind("0.038"), "p2p", "0.038", "3.1025", "8.6610", layer="gbl"),
            sample(spacing_kind("0.045"), "c2c", "0.045", "7.5498", "16.3389"),
            sample(spacing_kind("0.045"), "l2l", "0.045", "6.0010", "1.3250"),
            sample(spacing_kind("0.062"), "p2c", "0.062", "2.1000", "3.6320"),
            sample(spacing_kind("0.085"), "p2p", "0.085", "7.6482", "3.1000"),
            sample(spacing_kind("0.130"), "c2l", "0.130", "3.2700", "2.1510"),
            sample(spacing_kind("0.036", same=True), "l2l", "0.036", "1.1620", "4.6680"),
            sample("review", "p2c", "0.039999", "5.6215", "3.3700", "临界值需复核"),
            sample("short", "unknown", "0.000", "1.6081", "3.5172", "不同网络接触"),
            sample("neck", "Surface", "0.056", "7.1250", "1.1080"),
        ]
        has_limit = any(item.kind == "limit" for item in findings)
        states = ("制程异常", "待复核", "网络短路") if (has_limit or True) else ("待复核",)
        return LineCheckResult(
            states=states, warning_level=line_check_level(states),
            notes=("未建立 Profile，按整层图形检查",),
            findings=tuple(findings),
            ok=True,
            step=request.step,
            layers=tuple(request.layers),
            min_spacing="0.032",
            min_spacing_count=1,
            min_width="0.070",
            min_width_count=81,
            message=(
                f"{request.step}：已检查 {'、'.join(request.layers)}\n"
                "最小线宽 0.070 mm（D 码 r2.754，gtl），出现 81 处\n"
                "最小线距 0.032 mm，出现 1 处\n"
                "最小线距取自结果窗口分类「Pad to pad」\n"
                "最小线宽取自有效走线（gtl）\n"
                "位置查看栏已就绪：点「定位」即可在 Genesis 对应线路层显示该处\n"
                "各分类最小间距（mm）：Pad to pad 0.032、Pad to circuit 0.062、"
                "Circuit to circuit 0.045、Line to Line 0.045、Circuit to Line 0.130"
            ),
            spacing_place=LineCheckPlace(
                "Pad to pad",
                "gtl",
                "7.1182",
                "5.1040",
                job="2P43217A0",
                step=request.step,
                size_mm="0.032",
                span_mm="0.032",
                x1="7.1022000",
                y1="5.1040000",
                x2="7.1342000",
                y2="5.1040000",
            ),
            width_place=LineCheckPlace(
                "r2.754",
                "gtl",
                "6.3129",
                "16.8303",
                job="2P43217A0",
                step=request.step,
                size_mm="0.070",
                span_mm="1.8000",
                x1="6.3129000",
                y1="16.7953000",
                x2="6.3129000",
                y2="16.8653000",
            ),
            min_annular="0.178",
            min_annular_count=2,
            annular_place=LineCheckPlace(
                "PTH (Comp) Annular ring",
                "gtl",
                "4.2150",
                "8.9020",
                1,
                job="2P43217A0",
                step=request.step,
                size_mm="0.178",
                span_mm="0.178",
            ),
            min_pth2c="0.195",
            pth2c_place=LineCheckPlace(
                "PTH to Copper",
                "gtl",
                "5.1280",
                "11.4020",
                1,
                job="2P43217A0",
                step=request.step,
                size_mm="0.195100000",
                span_mm="0.195100000",
            ),
            spacing_limit_mm=limit,
        )

    def locate(self, request: LineCheckLocateRequest) -> LineCheckLocateResult:
        if not request.place.ready:
            return LineCheckLocateResult(False, "没有可用的位置，请重新跑一次检查。")
        step = request.step or request.place.step or "edit"
        if request.place.has_ruler:
            ruler = request.ruler_layer or "xytd_lr_a1b2c3d4"
            return LineCheckLocateResult(
                True,
                f"预览模式：已在 {step} / {request.place.layer} 绘制虚拟标尺（临时层 {ruler}），请到 Genesis 图形窗口查看",
                ruler_layer=ruler,
            )
        return LineCheckLocateResult(
            True,
            f"预览模式：已在 {step} / {request.place.layer} 高亮定位，请到 Genesis 图形窗口查看",
        )

    def clear_ruler(self, job: str = "", step: str = "", ruler_layer: str = "") -> LineCheckLocateResult:
        return LineCheckLocateResult(True, f"预览模式：已清除虚拟标尺层 {ruler_layer or 'xytd_lr_a1b2c3d4'}")

    def close_results(self, job: str = "", step: str = "", *, clear_markers: bool = True,
                      ruler_layer: str = "") -> None:
        return None


class _PreviewInstallerService:
    """无载荷环境下的安装向导离线预览服务。"""

    def load_context(self) -> InstallerContext:
        return InstallerContext(
            app_name="鑫盈通达 CAM",
            version=APP_VERSION,
            default_install_dir="D:/XYTD_CAM",
            detected_genesis_dir="C:/genesis",
            detected_genesis_dirs=("C:/genesis",),
            hotkey="F10",
            existing_f10_script="",
            already_installed=False,
        )

    def inspect_genesis_dir(self, genesis_dir: str) -> Tuple[bool, str]:
        if not genesis_dir:
            return False, "请选择包含 sys 子目录的 Genesis 根目录。"
        return True, f"已检测到 Genesis 目录：{genesis_dir}/sys"

    def install(self, request: InstallRequest, on_progress=None) -> InstallResult:
        if on_progress:
            on_progress(35, "预览：正在解压运行套件…")
            on_progress(75, "预览：正在写入 xytd_dock.csh 与 F10 绑定…")
            on_progress(100, "预览：安装完成")
        return InstallResult(
            ok=True,
            install_dir=request.install_dir,
            genesis_dir=request.genesis_dir,
            csh_path=f"{request.genesis_dir}/sys/scripts/xytd_dock.csh",
            bindings_path=f"{request.genesis_dir}/sys/bindings",
            message="预览安装完成",
        )

    def uninstall(self, request: InstallRequest, on_progress=None) -> InstallResult:
        if on_progress:
            on_progress(50, "预览：正在还原 F10 绑定…")
            on_progress(100, "预览：卸载完成")
        return InstallResult(
            ok=True,
            install_dir=request.install_dir,
            genesis_dir=request.genesis_dir,
            message="预览卸载完成",
        )


class _PreviewRecorderService:
    """无 Genesis 环境下的需求采集器离线预览服务。"""

    def __init__(self) -> None:
        self._started_at: float = 0.0
        self._notes: List[RecorderNote] = []

    def load_context(self) -> RecorderContext:
        desktop = (Path.home() / "Desktop").as_posix()
        return RecorderContext(
            default_log_dir="C:/tmp",
            default_output_dir=desktop,
            detected_log_count=2,
            log_dir_valid=True,
            status_message="预览模式 · 已检测到 2 份 Genesis 日志",
        )

    def inspect_log_dir(self, log_dir: str) -> Tuple[bool, str]:
        if not log_dir:
            return False, "请指定 Genesis 日志目录（默认 C:/tmp）。"
        return True, f"已就绪：监听 {log_dir}/log-genflex*"

    def start_recording(self, log_dir: str) -> None:
        self._started_at = time.monotonic()
        self._notes = []

    def poll_snapshot(self) -> RecorderSnapshot:
        elapsed = int(time.monotonic() - self._started_at) if self._started_at else 0
        cmds = (
            "open_entity,job=2s43462a0,type=step,name=edit,iconic=no",
            "affected_layer,name=gtl,mode=single,affected=yes",
            "dfm_teardrop,min_pad=0.3,length=0.5",
        )
        return RecorderSnapshot(
            recording=bool(self._started_at),
            elapsed_seconds=elapsed,
            command_count=elapsed + 5,
            clean_command_count=min(elapsed + 3, 18),
            note_count=len(self._notes),
            active_jobs=("2s43462a0",),
            recent_commands=cmds,
        )

    def add_note(self, text: str) -> RecorderNote:
        elapsed = int(time.monotonic() - self._started_at) if self._started_at else 0
        note = RecorderNote("15:40:00", elapsed, text)
        self._notes.append(note)
        return note

    def stop_and_export(self, request: RecorderExportRequest) -> RecorderExportResult:
        self._started_at = 0.0
        name = request.feature_name or "未命名需求"
        zip_path = f"{request.output_dir.rstrip('/')}/需求采集_{name}_20261207_154000.zip"
        return RecorderExportResult(
            ok=True,
            zip_path=zip_path,
            output_dir=request.output_dir,
            command_count=12,
            clean_command_count=8,
            note_count=len(self._notes),
            jobs=("2s43462a0",),
            steps=("edit",),
            message="预览导出完成",
        )

    def cancel_recording(self) -> None:
        self._started_at = 0.0
        self._notes = []


class _PreviewOriginService:
    def __init__(self, action):
        self.action = action
        self._step = "orig"

    def load_context(self, step=None, *, resume_keys=()):
        layers = (
            LayerMeta("gko"), LayerMeta("top.art", "board", "signal", "top"),
            LayerMeta("inner", "board", "mixed", "inner"),
            LayerMeta("bottom.art", "board", "signal", "bottom"),
            LayerMeta("gko+++"), LayerMeta("top+++"),
        )
        return OriginContext("2P43217A0", step or self._step, ("orig", "set", "pnl"), layers,
                             "gko", "edit", False, "top.art")

    def preview(self, request):
        self._step = request.step
        points = ((12., 8.), (76., 8.), (76., 28.), (56., 28.), (56., 48.), (12., 48.), (12., 8.))
        shape = tuple((*p, *q) for p, q in zip(points, points[1:]))
        stages = request.stages or (self.action,)
        offset = "zero_point" in stages and "zero_point" not in request.completed
        return OriginResult(True, "离线预览", token="preview", segments=shape,
                            completed=request.completed,
                            dx=-12. if offset else 0., dy=-8. if offset else 0.)

    def run(self, request):
        message = "top.art 已选中 18 个 PAD" if self.action == "select_pad" else "操作完成"
        return OriginResult(True, "预览 · " + message, completed=request.stages)

    def locate(self, request):
        return OriginResult(True, "预览 · 已定位")
