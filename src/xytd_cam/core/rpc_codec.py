"""Genesis RPC 的版本信封与类型编解码。"""

import json
from dataclasses import MISSING, fields, is_dataclass
from typing import Any, Dict, Mapping, Optional, Sequence, Tuple, Union, cast, get_args, get_origin, get_type_hints

from xytd_cam import contracts

RPC_PROTOCOL_VERSION = 1

_HINTS_CACHE: dict[type, dict[str, Any]] = {}
_LOCAL_TYPES = ("_", "Dock", "GenesisConnection", "Install", "Recorder", "RpcToolPolicy")
_DATACLASSES = {
    name: cls for name, cls in vars(contracts).items()
    if isinstance(cls, type) and cls.__module__.startswith("xytd_cam.contracts")
    and is_dataclass(cls) and not name.startswith(_LOCAL_TYPES)
}
_SCALARS = (type(None), bool, int, float, str)
_TAGS = {"__tuple__", "__dc__", "__dict__"}


def encode_value(value: object) -> Any:
    cls = type(value)
    if cls in _SCALARS:
        return value
    if cls is tuple:
        return {"__tuple__": [encode_value(item) for item in cast(tuple, value)]}
    if cls is list:
        return [encode_value(item) for item in cast(list, value)]
    if cls is dict:
        value = cast(dict, value)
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
        args = get_args(expected)
        if args[-1] is not Ellipsis:
            return type(value) is tuple and len(value) == len(args) and all(
                _matches_type(item, kind) for item, kind in zip(value, args))
        item_type = args[0]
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

    # V1.58 之前的线宽线距结果可能带有已停用的 report_path 字段。
    if name == "LineCheckResult" and type(payload.get("report_path")) is str:
        payload = {key: value for key, value in payload.items() if key != "report_path"}
    if cls not in _HINTS_CACHE:
        _HINTS_CACHE[cls] = get_type_hints(cls)
    hints = _HINTS_CACHE[cls]
    if payload.keys() - hints.keys():
        raise ValueError(f"{name} 含有未知 RPC 字段。")
    values = {key: decode_value(raw) for key, raw in payload.items()}
    for field in fields(cls):
        key = field.name
        if key in values:
            if not _matches_type(values[key], hints[key]):
                raise ValueError(f"{name}.{key} 的 RPC 字段类型错误。")
        elif field.default is MISSING and field.default_factory is MISSING:
            raise ValueError(f"{name} 缺少必填 RPC 字段 {key}。")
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
        return [decode_value(item) for item in cast(list, data)]
    if cls is not dict or any(type(key) is not str for key in cast(dict, data)):
        raise ValueError("RPC 数据格式错误。")
    data = cast(dict, data)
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


def _write_envelope(**data) -> str:
    return json.dumps({"version": RPC_PROTOCOL_VERSION, **data}, ensure_ascii=False, allow_nan=False)


def _unique_fields(pairs) -> dict:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"RPC JSON 字段重复：{key}")
        result[key] = value
    return result


def _read_envelope(text: str) -> dict:
    data = json.loads(text, parse_constant=_invalid_constant, object_pairs_hook=_unique_fields)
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
    return _write_envelope(tool_id=tool_id, action=action, args=[encode_value(value) for value in args],
                           kwargs={key: encode_value(value) for key, value in (kwargs or {}).items()})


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
    if ok:
        return _write_envelope(ok=ok, result=encode_value(result))
    return _write_envelope(ok=ok, error_type=error_type, message=message)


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
