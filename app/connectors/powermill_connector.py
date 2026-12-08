from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Dict, List, Optional

try:
    import pythoncom
except ImportError:  # pragma: no cover - installed only on Windows
    pythoncom = None

try:
    import win32com.client
except ImportError:  # pragma: no cover - installed only on Windows
    win32com = None


logger = logging.getLogger("powermill_strategy_app")
logger.setLevel(logging.INFO)
if not logger.handlers:
    log_dir = Path(__file__).resolve().parents[2] / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    file_handler = logging.FileHandler(log_dir / "powermill_debug.log", encoding="utf-8")
    file_handler.setLevel(logging.INFO)
    formatter = logging.Formatter("%(asctime)s - %(levelname)s - %(name)s - %(message)s")
    file_handler.setFormatter(formatter)
    logger.addHandler(file_handler)

    stream_handler = logging.StreamHandler()
    stream_handler.setLevel(logging.INFO)
    stream_handler.setFormatter(formatter)
    logger.addHandler(stream_handler)

logger.propagate = False


class PowerMillConnector:
    """COM-bridge to the running Autodesk PowerMill instance."""

    PROG_IDS = [
        "PowerMill.Application",
        "PowerMill.Application.2024",
        "Autodesk.PowerMill.Application",
        "Autodesk.PowerMill.Application.2024",
        "PowerMill.Application.2023",
        "PowerMill.Application.2022",
    ]

    def __init__(self, settings) -> None:
        self.settings = settings
        self.app: Optional[Any] = None
        self.project: Optional[Any] = None
        self.model: Optional[Any] = None
        self.project_name: Optional[str] = None
        self.model_name: Optional[str] = None
        self._connected = False
        self._status_message = "not connected"
        self._last_error: Optional[str] = None
        self.logger = logger

    def _try_get_active_object(self):
        if win32com is None:
            self._last_error = "win32com not available on this system. PowerMill COM is only available on Windows."
            self.logger.error(self._last_error)
            return None
        for prog_id in self.PROG_IDS:
            try:
                obj = win32com.client.GetActiveObject(prog_id)
                self.logger.info("PowerMill object found via GetActiveObject: %s", prog_id)
                return obj
            except Exception as exc:
                detail = f"GetActiveObject failed for {prog_id}: {exc}"
                self.logger.warning(detail)
                if self._last_error is None:
                    self._last_error = detail
                continue
        return None

    def _try_dispatch_object(self):
        if win32com is None:
            self._last_error = "win32com not available on this system. PowerMill COM is only available on Windows."
            self.logger.error(self._last_error)
            return None
        for prog_id in self.PROG_IDS:
            try:
                obj = win32com.client.Dispatch(prog_id)
                self.logger.info("PowerMill object found via Dispatch: %s", prog_id)
                return obj
            except Exception as exc:
                detail = f"Dispatch failed for {prog_id}: {exc}"
                self.logger.warning(detail)
                if self._last_error is None:
                    self._last_error = detail
                continue
        if self._last_error is None:
            self._last_error = "No running PowerMill instance detected in the current Windows session."
        return None

    def connect(self) -> bool:
        if self.app is not None:
            self.logger.info("PowerMill connection already cached and valid.")
            return True

        self._last_error = None
        self.logger.info("Starting PowerMill COM connection attempt. Tried prog IDs: %s", self.PROG_IDS)

        com_initialized = False
        try:
            if pythoncom is not None:
                self.logger.info("Initializing COM apartment for PowerMill access.")
                pythoncom.CoInitialize()
                com_initialized = True
                self._com_initialized = True

            self.app = self._try_get_active_object() or self._try_dispatch_object()
            if self.app is None:
                self._connected = False
                self._status_message = self._last_error or "PowerMill COM object was not found. Start PowerMill and retry."
                self.logger.error("PowerMill connection failed: %s", self._status_message)
                return False

            self._connected = True
            self._status_message = "connected to running PowerMill instance"
            self._last_error = None
            self.logger.info("PowerMill connection successful. Status: %s", self._status_message)

            try:
                self.project = getattr(self.app, "Project", None)
                self.logger.info("PowerMill project reference obtained: %s", self.project is not None)
                if self.project is not None:
                    self.project_name = getattr(self.project, "Name", None)
            except Exception as exc:
                self._last_error = f"Unable to access PowerMill Project: {exc}"
                self.logger.exception(self._last_error)
                self.project = None
                self.project_name = None

            try:
                if self.project is not None and hasattr(self.project, "Models") and len(self.project.Models) > 0:
                    self.model = self.project.Models[0]
                    self.model_name = getattr(self.model, 'Name', None)
                    self.logger.info("PowerMill model loaded: %s", self.model_name)
            except Exception as exc:
                self._last_error = f"Unable to access PowerMill models: {exc}"
                self.logger.exception(self._last_error)
                self.model = None
                self.model_name = None

            return True
        except Exception as exc:
            self._last_error = f"COM initialization failed: {exc}"
            self.logger.exception(self._last_error)
            self.app = None
            self._connected = False
            self._status_message = self._last_error
            return False
        finally:
            # Keep COM initialized while DoCommand operations use this connector.
            # The caller may explicitly close the connector through close().
            pass

    def get_connection_status(self) -> Dict[str, object]:
        connected = self.connect()

        project_name = self.project_name
        model_name = self.model_name
        model_count = 0
        stock_count = 0

        try:
            if self.project is not None:
                model_count = len(self.project.Models)
                stock_count = len(self.project.StockModels)
        except Exception:
            model_count = 0
            stock_count = 0

        return {
            "connected": connected,
            "mode": "live" if connected else (self.settings.simulation_mode or "demo"),
            "host": self.settings.host,
            "port": self.settings.port,
            "status": self._status_message,
            "error": self._last_error or ("" if connected else self._status_message),
            "project_name": project_name,
            "model_name": model_name,
            "models_count": model_count,
            "stock_models_count": stock_count,
        }

    def get_active_model_summary(self) -> Dict[str, object]:
        if not self.connect():
            return {"connected": False, "message": self._status_message}

        summary: Dict[str, object] = {
            "connected": True,
            "project_name": self.project_name,
            "model_name": self.model_name,
            "model_count": 1 if self.model is not None else 0,
            "stock_models_count": 0,
            "source": "PowerMill",
        }

        try:
            project = self.project
            summary["project_name"] = getattr(project, "Name", None) or summary["project_name"]
            summary["model_count"] = len(project.Models)
            summary["stock_models_count"] = len(project.StockModels)
            if summary["model_count"]:
                summary["model_name"] = getattr(project.Models[0], "Name", None) or summary["model_name"]
            elif self.model is not None:
                summary["model_name"] = getattr(self.model, "Name", None) or summary["model_name"]
        except Exception as exc:
            summary["message"] = f"Failed to read PowerMill project: {exc}"
            return summary

        summary["message"] = "PowerMill project and model are available"
        return summary

    def _read_property(self, obj: Any, names: List[str]) -> Any:
        for name in names:
            try:
                value = getattr(obj, name)
                if callable(value):
                    continue
                if value is not None:
                    return value
            except Exception:
                continue
        return None

    def _get_model_bounding_box(self) -> Optional[List[float]]:
        if self.model is None:
            return None

        bounds = self._read_property(self.model, ["BoundingBox", "Bounds", "Extents", "LimitBox", "Size"])
        if bounds is not None:
            try:
                values = list(bounds)
                if len(values) == 6:
                    x0, y0, z0, x1, y1, z1 = (float(v) for v in values)
                    return [
                        max(abs(x1 - x0), 1.0),
                        max(abs(y1 - y0), 1.0),
                        max(abs(z1 - z0), 1.0),
                    ]
                if len(values) == 3:
                    return [max(float(v), 1.0) for v in bounds]
            except Exception:
                pass

        length = self._read_property(self.model, ["Length", "SizeX", "MaxX"])
        width = self._read_property(self.model, ["Width", "SizeY", "MaxY"])
        height = self._read_property(self.model, ["Height", "SizeZ", "MaxZ"])
        if length is not None or width is not None or height is not None:
            try:
                return [
                    max(float(length or 1.0), 1.0),
                    max(float(width or 1.0), 1.0),
                    max(float(height or 1.0), 1.0),
                ]
            except Exception:
                pass

        return None

    def get_active_model_snapshot(self) -> Dict[str, object]:
        summary = self.get_active_model_summary()
        if not summary.get("connected"):
            return summary

        bounding_box = self._get_model_bounding_box()
        return {
            "source": "powermill",
            "project_name": summary.get("project_name"),
            "model_name": summary.get("model_name"),
            "models_count": summary.get("model_count", 0),
            "stock_models_count": summary.get("stock_models_count", 0),
            "volume_mm3": 0.0,
            "bounding_box_mm": bounding_box or [],
            "surface_area_mm2": 0.0,
            "max_depth_mm": bounding_box[2] if bounding_box else 0.0,
            "face_count": 0,
            "vertices_count": 0,
            "machining_zones": ["roughing", "semi_finishing", "finishing"],
            "geometry_verified": bounding_box is not None,
        }

    def execute_command(self, command: str) -> Dict[str, object]:
        if not self.connect():
            return {"ok": False, "message": self._status_message, "command": command}

        try:
            self.app.DoCommand(command)
            return {"ok": True, "message": "Command executed", "command": command}
        except Exception as exc:  # pragma: no cover - depends on PowerMill API behavior
            return {"ok": False, "message": str(exc), "command": command}

    def close(self) -> None:
        if pythoncom is not None and self._com_initialized:
            try:
                pythoncom.CoUninitialize()
                self.logger.info("COM apartment released after PowerMill operations.")
            except Exception:
                pass
            self._com_initialized = False

    def create_toolpaths(self, strategies: List[Any]) -> Dict[str, object]:
        if not self.connect():
            return {"ok": False, "message": self._status_message, "created": [], "failed": [], "macro_path": None}

        macro_lines = [
            "// Generated by PowerMill Strategy Workstation",
            "// Imported from verified PowerMill 2024 templates.",
        ]
        created = []
        failed = []

        template_by_category = {
            "roughing": "Feature-Machining/Feature-Pocket-Area-Clearance.ptf",
            "semi_finishing": "Finishing/Raster-Finishing.002.ptf",
            "finishing": "Finishing/Profile-Finishing.ptf",
            "drilling": "Drilling/Drilling.ptf",
        }

        tool_library = getattr(self.settings, "tool_library", [])
        created_tools = set()

        ordered_strategies = sorted(
            strategies,
            key=lambda item: getattr(item, "parameters", {}).get("sequence", 99),
        )
        for strategy in ordered_strategies:
            name = str(getattr(strategy, "name", "Strategy")).replace('"', "")
            tool_name = str(getattr(strategy, "tool_name", "")).replace('"', "")
            category = str(getattr(strategy, "category", "roughing")).lower()
            template = template_by_category.get(category, template_by_category["roughing"])
            tool_config = next((tool for tool in tool_library if tool.name == tool_name), None)

            tool_commands = []
            tool_result = {"name": tool_name, "created": False}
            if tool_config is not None and tool_name not in created_tools:
                pm_tool_type = "DRILL" if tool_config.tool_type.lower() == "drill" else "ENDMILL"
                tool_commands = [
                    f"CREATE TOOL ; {pm_tool_type}",
                    f"RENAME TOOL ; \"{tool_name}\"",
                    f"EDIT TOOL ; DIAMETER {tool_config.diameter_mm:.3f}",
                    f"EDIT TOOL ; OVERHANG {tool_config.flute_length_mm:.3f}",
                ]
                created_tools.add(tool_name)

            commands = tool_commands + [
                f'IMPORT TEMPLATE ENTITY TOOLPATH "{template}"',
                f'RENAME TOOLPATH ; "{name}"',
                f'PRINT "Active tool: {tool_name}"' if tool_config is not None else 'PRINT "Tool is not configured"',
                f'PRINT "Feed: {getattr(strategy, "feed_rate", 0):.1f} mm/min; RPM: {getattr(strategy, "spindle_rpm", 0)}"',
                f'PRINT "Plunge: angled_and_incremental; Pocket bounds: enabled"' if category == "roughing" else 'PRINT "Plunge: incremental_stepdown"',
                f'PRINT "Strategy: {name}; Tool: {tool_name}; Category: {category}"',
            ]
            macro_lines.append("\n".join(commands))

            strategy_failed = False
            for command in commands:
                try:
                    self.app.DoCommand(command)
                except Exception as exc:
                    failed.append({"name": name, "command": command, "error": str(exc)})
                    strategy_failed = True
                    break

            if not strategy_failed:
                tool_result["created"] = tool_config is not None
                created.append({"name": name, "tool": tool_name, "tool_created": tool_result["created"], "commands": commands})

        macro_path = Path(__file__).resolve().parents[2] / "logs" / "generated_strategies.mac"
        macro_path.parent.mkdir(parents=True, exist_ok=True)
        macro_path.write_text("\n".join(macro_lines) + "\n", encoding="utf-8")

        result = {
            "ok": not failed,
            "message": "Toolpath creation finished",
            "created": created,
            "failed": failed,
            "macro_path": str(macro_path),
        }
        self.close()
        return result

    def send_command(self, command: str) -> Dict[str, object]:
        return self.execute_command(command)
