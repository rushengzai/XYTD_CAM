"""钻带窗口只读查询及清孔前的板层选择复核。"""

from __future__ import annotations

from xytd_cam.core.drl_selection import board_drill_names, is_empty_drill_layer
from xytd_cam.core.genesis_client import GenesisClient
from xytd_cam.core.step_naming import load_step_naming_config
from xytd_cam.modules.delete_dup_hole import require_drill_page
from xytd_cam.modules.output_drl_checks import _resolve_drill_steps
from xytd_cam.ui.contracts import LayerMeta, OutputDrlRequest


def _check_names(job, step, layers):
    if not layers or any(not word or any(c.isspace() or c in ",=/\\;\0" for c in word)
                         for word in (job, step, *layers)):
        raise ValueError("工单、Step 或板层名称无效，请刷新后重新选层。")


def _empty(client: GenesisClient, job: str, step: str, layer: str) -> bool:
    query = f"-t layer -e {job}/{step}/{layer}"
    tools = client.do_info_text(query + " -d TOOL -o break_sr", units="mm")
    features = client.do_info_text(query + " -d FEATURES -o break_sr", units="mm")
    return is_empty_drill_layer(layer, features, tools)


def empty_drill_layers(client: GenesisClient, request: OutputDrlRequest) -> tuple[str, ...]:
    """仅读取当前工单。待同步从属层的旧展开不能证明空层。"""
    job, step = request.job.strip(), request.step.strip()
    _check_names(job, step, request.layers)
    errors: list[str] = []
    with client.command_scope(errors):
        entry = require_drill_page(client, job)
        steps = client.list_steps(job)
        if step not in steps:
            raise RuntimeError(f"工单 {job} 缺少 Step {step}，请刷新。")
        matrix = client.list_layers(job, strict_metadata=True, fresh=True)
        if request.layers != board_drill_names(matrix):
            raise RuntimeError("板钻层清单或归属已变化，请刷新后重新选层。")
        _, sync = _resolve_drill_steps(client, job, steps, step, True, [], load_step_naming_config())
        empty = () if sync else tuple(
            name for name in request.layers if name.casefold() != "f01" and _empty(client, job, step, name)
        )
        require_drill_page(client, job, entry)
    if errors:
        raise RuntimeError("查询板层收尾失败，请核对现场后刷新。" + "、".join(errors))
    return empty


def verify_board_selection(client: GenesisClient, request: OutputDrlRequest, matrix: tuple[LayerMeta, ...],
                           *, stale: bool) -> None:
    """只核对快捷操作生成的清单，手选层一律交由完整预检与逐孔核验。"""
    if not request.board_layers and not request.manual_omissions:
        return
    job, step = request.job.strip(), request.step.strip()
    _check_names(job, step, request.board_layers)
    selected, manual = set(request.layers), set(request.manual_omissions)
    if (request.board_layers != board_drill_names(matrix)
            or tuple(row.name for row in matrix if row.name in selected) != request.layers
            or manual & selected
            or tuple(n for n in request.board_layers if n in manual) != request.manual_omissions):
        raise RuntimeError("板钻层清单或归属已变化，请刷新后重新选层。")
    for name in request.board_layers:
        if name in selected or name in manual:
            continue
        if name.casefold() == "f01" or stale or not _empty(client, job, step, name):
            raise RuntimeError(f"无法确认 {step}/{name} 可排除，请刷新后重新选层。未执行删除重孔。")
