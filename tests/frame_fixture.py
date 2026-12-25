"""Frame fixture."""




DWG_NOTES = (
    ("XYTD_FRAME_TEXT", (28, 700, 268, 775), ("细手指：", "菲林线宽：0.07MM", "蚀刻线宽：0.07±0.02MM")),
    ("XYTD_FRAME_TEXT", (268, 700, 583, 815), (
        "最小线宽：0.050±0.02", "最小线距：0.050±0.02", "补偿后：", "最小线宽：0.054", "最小线距：0.045",
    )),
    ("XYTD_FRAME_GREEN", (248, 100, 508, 162), ("钢片地阻值小于3欧姆", "钢片地阻值小于10欧姆")),
    ("XYTD_FRAME_RED", (248, 26, 508, 100), ("覆盖膜颜色：黄色、黑色、白色", "有周期")),
)


def genesis_dxf(*, seed="AA", continuous=False, model=True, existing_frame_layers=False, fillmode=1,
                layers=(), entity_layers=None):
    """紧凑的 Genesis AC1015 夹具，含前后模型空间引用和 DIMSTYLE 的 105 句柄。"""
    layer_names = ["0"] + (["XYTD_FRAME_RED"] if existing_frame_layers else []) + list(layers)
    layer_records = []
    for index, layer_name in enumerate(layer_names):
        layer_records.append((
            (0, "LAYER"), (5, format(0x18 + index, "X")), (330, "8"), (2, layer_name),
            (62, 1 if layer_name == "XYTD_FRAME_RED" else 7), (6, "CONTINUOUS"),
        ))
    pairs = [
        (0, "SECTION"), (2, "HEADER"), (9, "$ACADVER"), (1, "AC1015"), (9, "$MEASUREMENT"), (70, 1),
        (9, "$HANDSEED"), (5, seed), (9, "$FILLMODE"), (70, fillmode),
        (0, "ENDSEC"), (0, "SECTION"), (2, "TABLES"),
    ]
    tables = (
        ("VPORT", "1", ()), ("LTYPE", "2", (
            ((0, "LTYPE"), (5, "12"), (330, "2"), (2, "continuous"), (70, 0)),
        ) if continuous else ()),
        ("STYLE", "3", (((0, "STYLE"), (5, "13"), (330, "3"), (2, "STANDARD"), (3, "txt")),)),
        ("VIEW", "4", ()), ("UCS", "5", ()),
        ("APPID", "6", (((0, "APPID"), (5, "16"), (330, "6"), (2, "ACAD"), (70, 0)),)),
        ("DIMSTYLE", "7", (((0, "DIMSTYLE"), (105, "1FF"), (330, "7"), (2, "STANDARD")),)),
        ("LAYER", "8", tuple(layer_records)),
        ("BLOCK_RECORD", "9", (((0, "BLOCK_RECORD"), (5, "30"), (330, "9"), (2, "*Model_Space")),) if model else ()),
    )
    for name, handle, records in tables:
        pairs.extend(((0, "TABLE"), (2, name), (5, handle), (330, "0"), (100, "AcDbSymbolTable"), (70, len(records))))
        for record in records:
            pairs.extend(record)
        pairs.append((0, "ENDTAB"))
    ent_layers = tuple(layers) if entity_layers is None else tuple(entity_layers)
    entities = [
        (0, "LINE"), (5, "33"), (102, "{ACAD_REACTORS"), (330, "FE"), (102, "}"), (330, "30"),
        (100, "AcDbEntity"), (8, "0"), (100, "AcDbLine"), (10, 91.25), (20, -0.5), (11, 103.25), (21, 2.1),
    ]
    for idx, layer_name in enumerate(ent_layers, 1):
        entities.extend((
            (0, "LINE"), (5, format(0x33 + idx, "X")), (330, "30"),
            (100, "AcDbEntity"), (8, layer_name), (100, "AcDbLine"),
            (10, float(idx)), (20, 0.0), (11, float(idx + 10)), (21, 0.0),
        ))
    pairs.extend((
        (0, "ENDSEC"), (0, "SECTION"), (2, "BLOCKS"),
        (0, "BLOCK"), (5, "31"), (330, "30"), (2, "*Model_Space"), (0, "ENDBLK"), (5, "32"), (330, "30"),
        (0, "ENDSEC"), (0, "SECTION"), (2, "ENTITIES"),
        *entities,
        (0, "ENDSEC"), (0, "SECTION"), (2, "OBJECTS"), (0, "DICTIONARY"), (5, "FE"), (100, "AcDbDictionary"),
        (0, "ENDSEC"), (0, "EOF"),
    ))
    return "".join(f"{code:>3}\r\n{value}\r\n" for code, value in pairs).encode("ascii")


def _pairs(data):
    lines = data.decode("ascii").splitlines()
    return [(int(code), value) for code, value in zip(lines[::2], lines[1::2])]


def _records(pairs):
    records = []
    for code, value in pairs:
        if code == 0:
            records.append([])
        records[-1].append((code, value))
    return records


def _section(pairs, name):
    start = pairs.index((2, name)) + 1
    return pairs[start:pairs.index((0, "ENDSEC"), start)]


def _table(pairs, name):
    data = _section(pairs, "TABLES")
    start = data.index((2, name)) - 1
    return _records(data[start:data.index((0, "ENDTAB"), start)])
