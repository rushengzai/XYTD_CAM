"""Preview edits."""

from __future__ import annotations

from typing import Optional
from xytd_cam.contracts import (
    CharEditContext, CharEditRequest, CharEditResult, CopperContext, CopperRequest, CopperResult,
    LayerMeta,
)


class _PreviewCopperScriptService:
    """无 Genesis 环境下的单片处理铜皮/DFM 预览服务。"""

    def __init__(self, action: str) -> None:
        self.action = action

    def load_context(self, step: Optional[str] = None) -> CopperContext:
        from xytd_cam.modules.copper.common import candidate_layer_names

        layers = (
            LayerMeta("gtl", "board", "signal", "top"),
            LayerMeta("l2", "board", "signal", "inner"),
            LayerMeta("gbl", "board", "signal", "bottom"),
            LayerMeta("gts", "board", "solder_mask", "top"),
            LayerMeta("gto", "board", "silk_screen", "top"),
            LayerMeta("gko", "board", "rout", "none"),
            LayerMeta("drl", "board", "drill", "none"),
            LayerMeta("steel", "misc", "document", "none"),
        )
        candidates = candidate_layer_names(self.action, layers)
        work = candidates[0] if candidates else ""
        return CopperContext(
            "2P43217A0", step or "edit", ("orig", "edit", "set", "pnl"),
            layers, work, candidates,
        )

    def run(self, request: CopperRequest) -> CopperResult:
        mode_tag = "（局部）" if request.mode == "partial" else "（整板）"
        layers_text = "、".join(request.layers)
        return CopperResult(
            True,
            f"预览 · {request.job}/{request.step}：{layers_text} 已完成{mode_tag}",
            action=self.action,
            mode=request.mode or "whole",
            work_layer=request.work_layer or (request.layers[0] if request.layers else ""),
            selected_count=len(request.layers) * 16,
        )


class _PreviewCharEditService:
    """无 Genesis 环境下的转圆点字离线预览服务。"""

    def load_context(self, step: Optional[str] = None) -> CharEditContext:
        layers = (
            LayerMeta("gto", "board", "silk_screen", "top"),
            LayerMeta("gbo", "board", "silk_screen", "bottom"),
            LayerMeta("gtl", "board", "signal", "top"),
            LayerMeta("gko", "board", "rout", "none"),
        )
        return CharEditContext(
            job="2P43217A0",
            step=(step or "edit").strip() or "edit",
            layers=layers,
            steps=("orig", "edit", "set", "pnl"),
            work_layer="gto",
            selected_count=12,
        )

    def run(self, request: CharEditRequest) -> CharEditResult:
        from xytd_cam.modules.char_geometry import dot_symbol, validate_params

        err = validate_params(request.height, request.dot_diameter, request.spacing, request.direction)
        if err:
            return CharEditResult(False, work_layer=request.work_layer, message=err)
        symbol = dot_symbol(request.dot_diameter)
        work = (request.work_layer or "").strip() or "gto"
        return CharEditResult(
            True,
            work_layer=work,
            processed_chars=4,
            symbol=symbol,
            message=f"预览 · 转圆点字完成（{work}），已处理 4 个字符，圆点符号 {symbol}。",
        )
