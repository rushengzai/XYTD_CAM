"""GenFlex 独立机台入口。由受信站点的 C Shell 以 -I -B -S 调用。"""

from __future__ import annotations

from hashlib import sha256
import json
import os
from pathlib import Path
import re
import stat
import sys

if __package__:
    from .drl_machine import hundredths, ordered_sizes, output, table
    from .drl_machine_input import check_via_source, parse_fields
else:
    if not sys.flags.isolated or not sys.flags.no_site or not sys.dont_write_bytecode:
        raise SystemExit("xytd_excellon requires -I -B -S")
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from drl_machine import hundredths, ordered_sizes, output, table
    from drl_machine_input import check_via_source, parse_fields

LOCK = "xytd_excellon.active"
MAX_INPUT = 2 * 1024 * 1024
FILENAME = re.compile(r"genflex[0-9a-f]+\.([1-9][0-9]{0,9})")


def _plain(path: Path, directory: bool) -> os.stat_result:
    info = path.lstat()
    kind = stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode) and info.st_nlink == 1
    if not kind or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise ValueError(f"拒绝链接或特殊文件 {path.name}")
    return info


def temporary() -> Path:
    base = Path(os.environ.get("GENESIS_TMP", ""))
    if not base.is_absolute() or base.drive.startswith("\\") or ".." in base.parts or not base.name:
        raise ValueError("GENESIS_TMP 不是独立的本地绝对路径")
    for directory in (*reversed(base.parents), base):
        _plain(directory, True)
    return base.resolve(strict=True)


def _local(base: Path, text: str, suffix: str = "") -> Path:
    path = Path(text)
    if (not path.is_absolute() or path.drive.startswith("\\") or ".." in path.parts
            or not FILENAME.fullmatch(path.name) or (suffix and suffix != path.suffix)
            or path.parent.resolve(strict=True) != base):
        raise ValueError("Hook 参数须为本次 GENESIS_TMP 下同一会话的临时文件")
    return base / path.name


def _new(path: Path, raw: bytes) -> None:
    with path.open("xb") as stream:
        stream.write(raw)


def _put(folder: Path, name: str, record: dict) -> None:
    _new(folder / name, json.dumps(record, ensure_ascii=True).encode("ascii"))


def _source(folder: Path) -> tuple[tuple, str]:
    path = folder / "rounds.txt"
    if not os.path.lexists(path):
        return (), ""
    if not 0 < _plain(path, False).st_size <= 32768:
        raise ValueError("TOOL 凭据大小异常")
    raw = path.read_bytes()
    rows = json.loads(raw)
    if (not isinstance(rows, list) or not rows or not isinstance(rows[0], list) or len(rows[0]) not in (3, 4, 5)
            or any(not isinstance(row, list) or len(row) != len(rows[0]) or type(row[0]) is not int or row[0] <= 0
                   or (len(row) == 4 and (row[3] not in ("hole", "slot") or row[0] > 600000))
                   or (row[1] not in ("Plate", "Nplate") and not (len(row) == 3 and row[1] == "Via"))
                   or type(row[2]) is not int or row[2] <= 0 for row in rows)):
        raise ValueError("本批 TOOL 凭据字段异常")
    source = tuple(map(tuple, rows))
    if len(rows[0]) in (4, 5):
        ordered_sizes(source)
    elif any(row[1] == "Via" for row in source):
        check_via_source(source)
    return source, sha256(raw).hexdigest()


def _process(base: Path, folder: Path, args: list[str]) -> None:
    if (len(args) < 3 or (args[0], args[1], len(args)) not in (("set_table", "2", 4), ("out_file", "1", 3))
            or any(not v.startswith("x") for v in args[2:])):
        raise ValueError("Hook 实参数量或格式不符")
    hook = args[0]
    source = _local(base, args[2][1:])
    if not 0 < _plain(source, False).st_size <= MAX_INPUT:
        raise ValueError("Hook 输入大小异常")
    raw = source.read_bytes()
    fields = parse_fields(raw)
    rounds, proof = _source(folder)
    if hook == "set_table":
        files = [_local(base, args[3][1:], source.suffix)]
        blocks = (table(fields, source=rounds),)
    else:
        blocks = output(fields, source=rounds)
        files = [_local(base, value, source.suffix)
                 for key in ("ncHEADER_PATH", "ncEOF_PATH", "ncTOOL_CHANGE", "ncTOOL_FINISH")
                 for value in fields[key]]
    if len(set([source, *files])) != len(files) + 1:
        raise ValueError("Hook 分块与参数文件重名")
    for name in files:
        try:
            name.lstat()
        except FileNotFoundError:
            continue
        raise ValueError(f"Hook 目标已占用 {name.name}")
    # 只生成原生 NC 要求的配刀表或头尾。中间换刀和路径由 Genesis 自行生成。
    for dest, block in zip(files, blocks):
        _new(dest, block)
    record = {"hook": hook, "source": source.name, "input": sha256(raw).hexdigest(),
              "index": 1 + sum(1 for _ in folder.glob("*.json")), "ncset": fields["ncSET"][0],
              "tools": proof, "blocks": [sha256(b).hexdigest() for b in blocks]}
    if hook == "set_table":
        by_rank = {int(row.split()[12]): row.split()[1].decode("ascii") for row in blocks[0].splitlines()}
        raw_sizes = [by_rank[k] for k in sorted(by_rank)]
    else:
        raw_sizes = fields["ncTOOL_SIZE"]
    if rounds and len(rounds[0]) in (4, 5):
        record["exact"] = [hundredths(v) for v in raw_sizes]
        record["sizes"] = [(n + 50) // 100 for n in record["exact"]]
    else:
        record["sizes"] = list(map(int, raw_sizes))
    _put(folder, source.name + ".json", record)


def execute(args: list[str]) -> None:
    base = temporary()
    lock = base / LOCK
    if _plain(lock, False).st_size != 32:
        raise ValueError("独立机台需由工作台发起")
    token = lock.read_text("ascii")
    if not re.fullmatch("[0-9a-f]{32}", token):
        raise ValueError("无效的机台批次")
    folder = base / ("xytd_excellon_" + token)
    _plain(folder, True)
    try:
        _process(base, folder, args)
    except Exception as exc:
        try:
            _put(folder, "failure.json", {"error": str(exc)[:512]})
        except OSError:
            pass
        raise


if __name__ == "__main__":
    try:
        root = Path(os.environ["GENESIS_DIR"]).resolve(strict=True)
        if Path(__file__).resolve().parent != root / "sys/hooks/ncd/xytd_excellon.d":
            raise ValueError("机台入口与本次 Genesis 根目录不符")
        execute(sys.argv[1:])
    except (OSError, KeyError, ValueError, RuntimeError) as error:
        print(f"xytd_excellon: {error}", file=sys.stderr)
        sys.exit(1)
