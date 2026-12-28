"""一次 profile_to_rout 创建的只读轮廓层。仅在归属和内容仍可核对时删除。"""

from contextlib import contextmanager
import re

from .origin_common import require_active, temporary_name
from .origin_snapshots import layer_snapshot, profile_edges


_ERRORS = (ValueError, RuntimeError, OSError, EOFError, TypeError, KeyError, IndexError, OverflowError)


def read_profile_edges(client, job, step):
    """在调用方的毫米单位作用域内取边，临时层清理成功后才返回。"""
    with profile_route(client, job, step) as (_, edges):
        return edges


def _identity(client, job, name, before):
    rows = tuple(client.list_layers(job, strict_metadata=True, fresh=True))
    matching = [row for row in rows if row.name.casefold() == name]
    if (len(matching) != 1 or matching[0].name != name
            or tuple(row for row in rows if row.name != name) != before):
        raise RuntimeError("未检出唯一新增的轮廓层或矩阵已变化")
    row = matching[0]
    if (row.context, row.layer_type, row.side) != ("board", "rout", "none"):
        raise RuntimeError("轮廓层属性不符")
    matrix = client.do_info(f"-t matrix -e {job}/matrix -d ROW -p name+polarity", units="mm")
    names, signs = matrix.get("gROWname"), matrix.get("gROWpolarity")
    if (not isinstance(names, list) or not isinstance(signs, list) or len(names) != len(signs)
            or [n for n in names if n] != [item.name for item in rows] or signs[names.index(name)] != "positive"):
        raise RuntimeError("轮廓层极性未确认")
    return rows


def _read(client, job, step, name, steps):
    if tuple(client.list_steps(job, fresh=True)) != steps:
        raise RuntimeError("Step 列表已变化")
    for other in steps:
        if other == step:
            continue
        path = f"-t layer -e {job}/{other}/{name} -d "
        if (str(client.do_info(path + "FEAT_HIST", units="mm").get("gFEAT_HISTtotal")) != "0"
                or client.do_info_text(path + "FEATURES", units="mm").strip()
                != f"### Layer - {name} features data ###"):
            raise RuntimeError(f"{other}/{name} 无法确认空层")
    path = f"-t layer -e {job}/{step}/{name} -d "
    count = client.do_info(path + "FEAT_HIST", units="mm").get("gFEAT_HISTtotal")
    text = client.do_info_text(path + "FEATURES", units="mm")
    snapshot = layer_snapshot(text, name)
    edges = profile_edges(text)
    if str(count) != str(snapshot.count) or snapshot.count != len(edges):
        raise RuntimeError("轮廓图元数量不一致")
    return text, edges


@contextmanager
def profile_route(client, job, step, *, kind="pr", keep=(), optional=False):
    name = temporary_name(client, job, kind)
    steps = tuple(client.list_steps(job, fresh=True))
    if (step not in steps or len({s.casefold() for s in steps}) != len(steps)
            or any(not re.fullmatch(r"[\w.+-]+", s) or s in (".", "..") for s in steps)):
        raise RuntimeError("无法确认轮廓层的 Step 范围")
    before = tuple(client.list_layers(job, strict_metadata=True, fresh=True))
    if any(row.name.casefold() == name for row in before):
        raise RuntimeError(f"轮廓层 {name} 已存在，已停止")
    require_active(client, job, step)
    # 回执异常时不得进入负责删除的 finally，哪怕此时已经查到同名层。
    unavailable = False
    try:
        if optional:
            status, answer = client.com("profile_to_rout", layer=name, width=1)
            if status != "0":
                if (not isinstance(status, str) or not re.fullmatch(r"[1-9][0-9]*", status)
                        or status == "10004" or client.communication_failed
                        or tuple(client.list_layers(job, strict_metadata=True, fresh=True)) != before
                        or tuple(client.list_steps(job, fresh=True)) != steps):
                    raise RuntimeError(f"原生轮廓回执或矩阵未确认：{status} {answer}")
                unavailable = True
        else:
            client.checked_com("profile_to_rout", layer=name, width=1)
        if not unavailable:
            rows = _identity(client, job, name, before)
            initial, edges = _read(client, job, step, name, steps)
        require_active(client, job, step)
    except _ERRORS as exc:
        raise RuntimeError(f"Profile 临时层 {name} 创建或归属未确认，保留现场：{str(exc) or type(exc).__name__}") from exc
    if unavailable:
        yield "", ()
        return
    try:
        yield name, edges
    finally:
        if name not in keep:
            try:
                require_active(client, job, step)
                if (_identity(client, job, name, before) != rows
                        or _read(client, job, step, name, steps)[0] != initial
                        or tuple(client.list_layers(job, strict_metadata=True, fresh=True)) != rows
                        or tuple(client.list_steps(job, fresh=True)) != steps):
                    raise RuntimeError("轮廓内容或矩阵已变化")
                require_active(client, job, step)
                errors = client.delete_layers_quietly((name,))
                if errors:
                    raise RuntimeError("、".join(errors))
                if tuple(client.list_layers(job, strict_metadata=True, fresh=True)) != before:
                    raise RuntimeError("删除后矩阵未恢复")
            except _ERRORS as exc:
                raise RuntimeError(f"Profile 临时层 {name} 清理未确认，请核查：{str(exc) or type(exc).__name__}") from exc
