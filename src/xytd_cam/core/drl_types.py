"""Genesis 钻孔层类型的协议单一真相源（2026-12-22 e105 实测对齐）。"""

from __future__ import annotations

from types import MappingProxyType

# Genesis 钻孔层 TOOL（gTOOLtype）与特征 .drill 属性的主镀别全集
TOOL_TYPES = ("plated", "non_plated", "via")

# Genesis 钻孔层 TOOL（gTOOLtype2）与 tools_tab_add(type2=...) 的次类型全集
TOOL_TYPE2_VALUES = ("standard", "press_fit", "laser", "photo")

# ncd_tools_table 输出的 ncrepTYPE 全集：
# 实测 PTH - Pressfit（plated + press_fit）归 Plate，
# Via - Laser（via + laser）与 Via - Photo（via + photo）归 Via；
# 同径混合不同 type2 时 ncd_tools_table 自动合并为单行。
NC_REPORT_TYPES = ("Plate", "Nplate", "Via")
NC_REPORT_SHAPES = ("hole", "slot", "text")

TOOL_TYPE_TO_NC = MappingProxyType({
    "plated": "Plate",
    "non_plated": "Nplate",
    "via": "Via",
})

# tools_tab_add(type=...) 仅接受 plate / nplate / via，兼容 info 与外部别称输入
TOOLS_TAB_TYPE_PARAM = MappingProxyType({
    "plated": "plate",
    "plate": "plate",
    "non_plated": "nplate",
    "non-plated": "nplate",
    "nonplated": "nplate",
    "nplated": "nplate",
    "nplate": "nplate",
    "via": "via",
})

# valor_dfm_nfpr 删重孔（pp_drill）覆盖的 6 类钻孔
DFM_DRILL_TYPES = (
    "PTH",
    "NPTH",
    "Via",
    "PTH - Pressfit",
    "Via - Laser",
    "Via - Photo",
)
DFM_DRILL_PARAM = ";".join(DFM_DRILL_TYPES)
