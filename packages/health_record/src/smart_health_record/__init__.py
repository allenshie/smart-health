"""smart-health-record：健康狀態記錄函式庫。"""
from .external import ExternalRecorder
from .masking import mask_text
from .monitor import HealthMonitor
from .recorder import NodeRecorder
from .server import StatusServer

__version__ = "0.2.0"

__all__ = ["ExternalRecorder", "HealthMonitor", "NodeRecorder", "StatusServer", "mask_text",
           "__version__"]
