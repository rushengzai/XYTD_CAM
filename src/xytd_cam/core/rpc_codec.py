"""Genesis RPC 的版本信封与类型编解码。"""

import json
from dataclasses import MISSING, fields
from typing import Any, Dict, Mapping, Optional, Sequence, Tuple, Union, get_args, get_origin, get_type_hints

from xytd_cam.ui import contracts

RPC_PROTOCOL_VERSION = 1

_DATACLASSES = {
    cls.__name__: cls for cls in (
        contracts.LayerMeta,
        contracts.MakeDwgContext, contracts.MakeDwgRequest, contracts.MakeDwgResult,
        contracts.MakeDwgExportRequest, contracts.MakeDwgExportResult,
        contracts.FengbianLayerStatus, contracts.FengbianContext, contracts.FengbianRequest, contracts.FengbianResult,
        contracts.OutputTgzContext, contracts.OutputTgzRequest, contracts.OutputTgzResult,
        contracts.DxfLayerOption, contracts.OutputDxfContext, contracts.OutputDxfRequest, contracts.OutputDxfResult,
        contracts.GerberLayerOption, contracts.NetlistMismatchGroup, contracts.NetlistCompareReport,
        contracts.OutputGerberContext, contracts.OutputGerberRequest, contracts.OutputGerberResult,
        contracts.OutputDrlContext, contracts.OutputDrlRequest, contracts.OutputDrlResult,
        contracts.EndholePlacement, contracts.EndholeContext, contracts.EndholeRequest, contracts.EndholeResult,
        contracts.AlignFrameLine, contracts.AlignFrameContext, contracts.AlignFrameRequest, contracts.AlignFrameResult,
        contracts.MarkSmtCorner, contracts.MarkSmtLayerTarget,
        contracts.AddMarkSmtContext, contracts.AddMarkSmtRequest, contracts.AddMarkSmtResult,
        contracts.StretchEdgeContext, contracts.StretchEdgeRequest, contracts.StretchEdgeResult,
        contracts.GoldAreaContext, contracts.GoldAreaRequest, contracts.GoldAreaResult,
        contracts.NetlistCompareContext, contracts.NetlistCompareRequest, contracts.NetlistCompareResult,
        contracts.SlotLayerInfo, contracts.SlotTool,
        contracts.SlotAddOneContext, contracts.SlotAddOneRequest, contracts.SlotAddOneResult,
        contracts.DeleteDupHoleContext, contracts.DeleteDupHoleRequest, contracts.DeleteDupHoleResult,
        contracts.LineCheckContext, contracts.LineCheckRequest, contracts.LineCheckResult,
        contracts.LineCheckPlace, contracts.LineCheckLocateRequest, contracts.LineCheckLocateResult,
    )
}
_FIELD_TYPES = {cls: get_type_hints(cls) for cls in _DATACLASSES.values()}
_SCALARS = (type(None), bool, int, float, str)
_TAGS = {"__tuple__", "__dc__", "__dict__"}


def encode_value(value: object) -> Any:
    cls = type(value)
    if cls in _SCALARS:
        return value
    if cls is tuple:
        return {"__tuple__": [encode_value(item) for item in value]}
    if cls is list:
        return [encode_value(item) for item in value]
    if cls is dict:
        if _TAGS.isdisjoint(value) and all(type(key) is str for key in value):
            return {key: encode_value(item) for key, item in value.items()}
        return {"__dict__": [[encode_value(key), encode_value(item)] for key, item in value.items()]}
    if _DATACLASSES.get(cls.__name__) is cls:
        return {"__dc__": cls.__name__, "fields": {
            field.name: encode_value(getattr(value, field.name)) for field in fields(cls)
        }}
    raise ValueError(f"不支持的 RPC 数据类型：{cls.__name__}")


def _matches_type(value: object, expected: Any) -> bool:
    origin = get_origin(expected)
    if origin is tuple:
        item_type, _ = get_args(expected)
        return type(value) is tuple and all(_matches_type(item, item_type) for item in value)
    if origin is Union:
        return any(_matches_type(value, choice) for choice in get_args(expected))
    if expected is float:
        return type(value) in (int, float)
    return type(value) is expected


def _decode_dataclass(data: dict) -> object:
    name = data["__dc__"]
    cls = _DATACLASSES.get(name) if type(name) is str else None
    if cls is None:
        raise ValueError(f"未知的 RPC 数据类：{name!r}")
    payload = data.get("fields")
    if data.keys() != {"__dc__", "fields"} or type(payload) is not dict:
        raise ValueError(f"{name} 的 RPC 字段格式错误。")

    cls_fields = fields(cls)
    field_names = {field.name for field in cls_fields}
    if payload.keys() - field_names:
        raise ValueError(f"{name} 含有未知 RPC 字段。")
    values = {}
    for field in cls_fields:
        if field.name in payload:
            value = decode_value(payload[field.name])
            if not _matches_type(value, _FIELD_TYPES[cls][field.name]):
                raise ValueError(f"{name}.{field.name} 的 RPC 字段类型错误。")
            values[field.name] = value
        elif field.default is MISSING and field.default_factory is MISSING:
            raise ValueError(f"{name} 缺少必填 RPC 字段 {field.name}。")
    return cls(**values)


def _decode_dict(items: object) -> dict:
    if type(items) is not list:
        raise ValueError("RPC 字典格式错误。")
    result = {}
    for entry in items:
        if type(entry) is not list or len(entry) != 2:
            raise ValueError("RPC 字典键值对格式错误。")
        key = decode_value(entry[0])
        try:
            if key in result:
                raise ValueError("RPC 字典含有重复键。")
            result[key] = decode_value(entry[1])
        except TypeError as exc:
            raise ValueError("RPC 字典的键不可哈希。") from exc
    return result


def decode_value(data: object) -> Any:
    cls = type(data)
    if cls in _SCALARS:
        return data
    if cls is list:
        return [decode_value(item) for item in data]
    if cls is not dict or any(type(key) is not str for key in data):
        raise ValueError("RPC 数据格式错误。")
    if "__dc__" in data:
        return _decode_dataclass(data)
    if "__tuple__" in data:
        items = data["__tuple__"]
        if data.keys() != {"__tuple__"} or type(items) is not list:
            raise ValueError("RPC 元组格式错误。")
        return tuple(decode_value(item) for item in items)
    if "__dict__" in data:
        if data.keys() != {"__dict__"}:
            raise ValueError("RPC 字典格式错误。")
        return _decode_dict(data["__dict__"])
    return {key: decode_value(item) for key, item in data.items()}


def _invalid_constant(value: str) -> None:
    raise ValueError(f"RPC JSON 含有非法数值：{value}")


def _read_envelope(text: str) -> dict:
    data = json.loads(text, parse_constant=_invalid_constant)
    if type(data) is not dict:
        raise ValueError("RPC JSON 信封必须为对象。")
    version = data.get("version")
    if type(version) is not int or version != RPC_PROTOCOL_VERSION:
        raise ValueError(f"不支持的 RPC 协议版本：{version!r}")
    return data


def encode_request(
    tool_id: str, action: str, args: Sequence[object] = (), kwargs: Optional[Mapping[str, object]] = None,
) -> str:
    if kwargs is not None and any(type(key) is not str for key in kwargs):
        raise ValueError("RPC 请求的关键字参数名必须为字符串。")
    return json.dumps({
        "version": RPC_PROTOCOL_VERSION, "tool_id": tool_id, "action": action,
        "args": [encode_value(value) for value in args],
        "kwargs": {key: encode_value(value) for key, value in (kwargs or {}).items()},
    }, ensure_ascii=False, allow_nan=False)


def decode_request(text: str) -> Tuple[str, str, Tuple[object, ...], Dict[str, object]]:
    """按工具、动作、位置参数与关键字参数返回请求。"""
    data = _read_envelope(text)
    if data.keys() != {"version", "tool_id", "action", "args", "kwargs"}:
        raise ValueError("RPC 请求字段不完整或含有未知字段。")
    tool_id, action, args, kwargs = (data[key] for key in ("tool_id", "action", "args", "kwargs"))
    if type(tool_id) is not str or type(action) is not str or not tool_id or not action:
        raise ValueError("RPC 请求的工具和动作必须为非空字符串。")
    if type(args) is not list or type(kwargs) is not dict:
        raise ValueError("RPC 请求的参数格式错误。")
    return tool_id, action, tuple(decode_value(value) for value in args), {
        key: decode_value(value) for key, value in kwargs.items()
    }


def encode_response(ok: bool, result: object = None, error_type: str = "", message: str = "") -> str:
    data = {"version": RPC_PROTOCOL_VERSION, "ok": ok}
    if ok:
        data["result"] = encode_value(result)
    else:
        data.update(error_type=error_type, message=message)
    return json.dumps(data, ensure_ascii=False, allow_nan=False)


def decode_response(text: str) -> Tuple[bool, object, str, str]:
    """按成功标志、结果、异常类型与异常消息返回响应。"""
    data = _read_envelope(text)
    ok = data.get("ok")
    if ok is True and data.keys() == {"version", "ok", "result"}:
        return True, decode_value(data["result"]), "", ""
    if ok is False and data.keys() == {"version", "ok", "error_type", "message"}:
        error_type, message = data["error_type"], data["message"]
        if type(error_type) is str and type(message) is str:
            return False, None, error_type, message
    raise ValueError("RPC 响应格式错误。")
