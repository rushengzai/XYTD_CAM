"""前后端共享数据契约与工具注册表（零 GUI 依赖）。"""

from xytd_cam.core.step_naming import PRESET_ORIG_EDIT, ROLE_SET, is_step_role

from .artwork import (
    LayerMeta, MakeDwgContext, MakeDwgFrameConfig, SmtBom, MakeDwgStandard, MakeDwgMaterial,
    MakeDwgRules, MakeDwgOverride, MakeDwgUnit, MakeDwgLabel, MakeDwgRequest, MakeDwgResult,
    MakeDwgPreviewCell, MakeDwgLayoutPreview, MakeDwgExportRequest, MakeDwgExportResult,
    LineCheckContext, LineCheckRequest, LineCheckPlace, LineFinding, line_check_level, LineCheckResult,
    LineCheckLocateRequest, LineCheckLocateResult, AlignFrameLine, AlignFrameContext, AlignFrameRequest,
    AlignFrameResult, MarkSmtCorner, MarkSmtLayerTarget, AddMarkSmtContext, AddMarkSmtRequest,
    AddMarkSmtResult, StretchEdgeContext, StretchEdgeRequest, StretchEdgeResult, CharEditContext,
    CharEditRequest, CharEditResult, CharSelectionInfo, OriginContext, OriginRequest, OriginResult,
)
from .copper import (
    DEFAULT_SUFFIX, DEFAULT_GRID_WIDTH, DEFAULT_GRID_SPACING, DEFAULT_HOLE_THRESHOLD,
    DEFAULT_TEARDROP_COPPER, DEFAULT_TEARDROP_HOLE, DEFAULT_GAP_SIZE, DEFAULT_CHAMFER_RADIUS,
    DEFAULT_SMOOTH_MODE, CopperContext, CopperRequest, CopperResult, COPPER_TOOLS, FENGBIAN_TITLES,
    FengbianLayerStatus, FengbianContext, FengbianRequest, FengbianResult, GoldAreaContext,
    GoldAreaRequest, GoldAreaResult,
)
from .drill import (
    EndholePlacement, EndholeContext, EndholeRequest, EndholeResult, SlotLayerInfo, SlotTool,
    SlotAddOneContext, SlotAddOneRequest, SlotAddOneResult, DeleteDupHoleContext, DeleteDupHoleRequest,
    DeleteDupHoleResult, DrillResizeLayerInfo, DrillClearance, DrillGapPlace, DrillResizeContext,
    DrillResizePick, DrillResizeRequest, DrillResizeResult, DrillSpacingFinding, DrillAnalysisContext,
    DrillAnalysisRequest, DrillAnalysisResult,
)
from .exports import (
    OutputTgzContext, OutputTgzRequest, OutputTgzResult, DxfLayerOption, OutputDxfContext,
    OutputDxfRequest, OutputDxfResult, GerberLayerOption, NetlistMismatchGroup, NetlistCompareReport,
    OutputGerberContext, OutputGerberRequest, OutputGerberResult, NetlistCompareContext,
    NetlistCompareRequest, NetlistCompareResult, OutputDrlContext, OutputDrlRequest, OutputDrlResult,
)
from .impedance import ImpedanceContext, ImpedancePlace, ImpedanceRequest, ImpedanceResult
from .tools import (
    APP_VERSION, MODULE_VERSIONS, RECORDER_VERSION, module_version,
    DockToolItem, GenesisConnectionStatus, DockLaunchResult, InstallerContext, InstallRequest,
    InstallResult, RecorderContext, RecorderNote, RecorderSnapshot, RecorderExportRequest,
    RecorderExportResult, ToolSpec, GEOMETRY_TOOLS, OPERATION_TOOLS, TOOL_SPECS,
    RpcToolPolicy, RPC_TOOL_POLICIES, get_rpc_policy,
)
