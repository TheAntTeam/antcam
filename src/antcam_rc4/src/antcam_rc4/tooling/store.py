"""SQLite tool registry: physical IDs, usage history, wear and recommendations."""

from __future__ import annotations

import json
import sqlite3
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

from antcam_rc4.tooling.models import (
    Tool,
    ToolEvent,
    ToolMeasurement,
    ToolModel,
    ToolRecommendation,
    ToolUsage,
)
from antcam_rc4.tooling.wear import confidence, severity_factor, status_from_wear, wear_increment

if TYPE_CHECKING:
    from antcam_rc4.calculators.models import CutResult

_SCHEMA = """
PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS tool_models (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    kind TEXT NOT NULL,
    diameter_mm REAL NOT NULL,
    flutes INTEGER NOT NULL,
    material TEXT NOT NULL DEFAULT '',
    coating TEXT NOT NULL DEFAULT '',
    vendor TEXT NOT NULL DEFAULT '',
    part_number TEXT NOT NULL DEFAULT '',
    cost REAL,
    currency TEXT NOT NULL DEFAULT 'EUR',
    corner_radius_mm REAL NOT NULL DEFAULT 0,
    v_angle_deg REAL,
    tip_diameter_mm REAL NOT NULL DEFAULT 0,
    flute_length_mm REAL,
    stickout_mm REAL,
    center_cutting INTEGER NOT NULL DEFAULT 0,
    plunge_capable INTEGER NOT NULL DEFAULT 0,
    ramp_capable INTEGER NOT NULL DEFAULT 1,
    helix_capable INTEGER NOT NULL DEFAULT 0,
    max_ramp_angle_deg REAL NOT NULL DEFAULT 10,
    max_axial_engagement_mm REAL,
    max_radial_engagement_mm REAL,
    chip_evacuation TEXT NOT NULL DEFAULT 'unknown',
    nominal_life_min REAL,
    nominal_life_mm REAL,
    nominal_life_mm3 REAL,
    vb_limit_mm REAL,
    regrindable INTEGER NOT NULL DEFAULT 0,
    max_regrinds INTEGER NOT NULL DEFAULT 0,
    source_id TEXT,
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS tools (
    id TEXT PRIMARY KEY,
    model_id TEXT NOT NULL REFERENCES tool_models(id),
    label TEXT NOT NULL DEFAULT '',
    serial TEXT NOT NULL DEFAULT '',
    location TEXT NOT NULL DEFAULT '',
    purchased_at TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'active',
    regrind_count INTEGER NOT NULL DEFAULT 0,
    current_diameter_mm REAL,
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS tool_usage (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tool_id TEXT NOT NULL REFERENCES tools(id),
    job_id TEXT NOT NULL DEFAULT '',
    operation_id TEXT NOT NULL DEFAULT '',
    material_id TEXT NOT NULL DEFAULT '',
    machine_id TEXT NOT NULL DEFAULT '',
    started_at TEXT NOT NULL,
    cut_time_s REAL NOT NULL DEFAULT 0,
    spindle_time_s REAL NOT NULL DEFAULT 0,
    cut_length_mm REAL NOT NULL DEFAULT 0,
    removed_volume_mm3 REAL NOT NULL DEFAULT 0,
    rpm REAL,
    feed_mm_min REAL,
    ae_mm REAL,
    ap_mm REAL,
    cooling_id TEXT NOT NULL DEFAULT '',
    note TEXT NOT NULL DEFAULT '',
    severity_factor REAL NOT NULL DEFAULT 1,
    wear_increment REAL NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS tool_usage_tool_time ON tool_usage(tool_id, started_at);

CREATE TABLE IF NOT EXISTS tool_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tool_id TEXT NOT NULL REFERENCES tools(id),
    kind TEXT NOT NULL,
    at TEXT NOT NULL,
    note TEXT NOT NULL DEFAULT '',
    data TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS tool_events_tool_time ON tool_events(tool_id, at);

CREATE TABLE IF NOT EXISTS tool_measurements (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tool_id TEXT NOT NULL REFERENCES tools(id),
    at TEXT NOT NULL,
    vb_mm REAL,
    note TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS tool_measurements_tool_time ON tool_measurements(tool_id, at);
"""


class ToolingError(RuntimeError):
    """A tooling operation could not be completed."""


def _now() -> str:
    return datetime.now(UTC).isoformat()


class ToolStore:
    """Local registry for tool models, physical tools and their wear history."""

    def __init__(self, path: str | Path, *, create: bool = True) -> None:
        self.path = Path(path)
        if create:
            self.path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(self.path))
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA foreign_keys = ON")
        if create:
            self._conn.executescript(_SCHEMA)
            self._migrate()
            self._conn.commit()

    def _migrate(self) -> None:
        tool_columns = {row[1] for row in self._conn.execute("PRAGMA table_info(tool_models)")}
        additions = {
            "flute_length_mm": "REAL",
            "stickout_mm": "REAL",
            "center_cutting": "INTEGER NOT NULL DEFAULT 0",
            "plunge_capable": "INTEGER NOT NULL DEFAULT 0",
            "ramp_capable": "INTEGER NOT NULL DEFAULT 1",
            "helix_capable": "INTEGER NOT NULL DEFAULT 0",
            "max_ramp_angle_deg": "REAL NOT NULL DEFAULT 10",
            "max_axial_engagement_mm": "REAL",
            "max_radial_engagement_mm": "REAL",
            "chip_evacuation": "TEXT NOT NULL DEFAULT 'unknown'",
        }
        for name, ddl in additions.items():
            if name not in tool_columns:
                self._conn.execute(f"ALTER TABLE tool_models ADD COLUMN {name} {ddl}")

    def close(self) -> None:
        self._conn.close()

    def __enter__(self) -> ToolStore:
        return self

    def __exit__(self, *_exc) -> None:
        self.close()

    # ------------------------------------------------------------------ models
    def add_model(self, model: ToolModel) -> None:
        self._conn.execute(
            """
            INSERT INTO tool_models (
                id, name, kind, diameter_mm, flutes, material, coating, vendor,
                part_number, cost, currency, corner_radius_mm, v_angle_deg,
                tip_diameter_mm, flute_length_mm, stickout_mm, center_cutting,
                plunge_capable, ramp_capable, helix_capable, max_ramp_angle_deg,
                max_axial_engagement_mm, max_radial_engagement_mm, chip_evacuation,
                nominal_life_min, nominal_life_mm, nominal_life_mm3, vb_limit_mm,
                regrindable, max_regrinds, source_id, notes, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                name=excluded.name, kind=excluded.kind, diameter_mm=excluded.diameter_mm,
                flutes=excluded.flutes, material=excluded.material, coating=excluded.coating,
                vendor=excluded.vendor, part_number=excluded.part_number, cost=excluded.cost,
                currency=excluded.currency, corner_radius_mm=excluded.corner_radius_mm,
                v_angle_deg=excluded.v_angle_deg, tip_diameter_mm=excluded.tip_diameter_mm,
                flute_length_mm=excluded.flute_length_mm, stickout_mm=excluded.stickout_mm,
                center_cutting=excluded.center_cutting, plunge_capable=excluded.plunge_capable,
                ramp_capable=excluded.ramp_capable, helix_capable=excluded.helix_capable,
                max_ramp_angle_deg=excluded.max_ramp_angle_deg,
                max_axial_engagement_mm=excluded.max_axial_engagement_mm,
                max_radial_engagement_mm=excluded.max_radial_engagement_mm,
                chip_evacuation=excluded.chip_evacuation,
                nominal_life_min=excluded.nominal_life_min, nominal_life_mm=excluded.nominal_life_mm,
                nominal_life_mm3=excluded.nominal_life_mm3, vb_limit_mm=excluded.vb_limit_mm,
                regrindable=excluded.regrindable, max_regrinds=excluded.max_regrinds,
                source_id=excluded.source_id, notes=excluded.notes
            """,
            (
                model.id,
                model.name,
                model.kind,
                model.diameter_mm,
                model.flutes,
                model.material,
                model.coating,
                model.vendor,
                model.part_number,
                model.cost,
                model.currency,
                model.corner_radius_mm,
                model.v_angle_deg,
                model.tip_diameter_mm,
                model.flute_length_mm,
                model.stickout_mm,
                int(model.center_cutting),
                int(model.plunge_capable),
                int(model.ramp_capable),
                int(model.helix_capable),
                model.max_ramp_angle_deg,
                model.max_axial_engagement_mm,
                model.max_radial_engagement_mm,
                model.chip_evacuation,
                model.nominal_life_min,
                model.nominal_life_mm,
                model.nominal_life_mm3,
                model.vb_limit_mm,
                int(model.regrindable),
                model.max_regrinds,
                model.source_id,
                model.notes,
                model.created_at or _now(),
            ),
        )
        self._conn.commit()

    def get_model(self, model_id: str) -> ToolModel | None:
        row = self._conn.execute("SELECT * FROM tool_models WHERE id = ?", (model_id,)).fetchone()
        return self._model_from_row(row) if row else None

    def list_models(self) -> list[ToolModel]:
        rows = self._conn.execute("SELECT * FROM tool_models ORDER BY id").fetchall()
        return [self._model_from_row(row) for row in rows]

    @staticmethod
    def _model_from_row(row: sqlite3.Row) -> ToolModel:
        data = dict(row)
        for key in ("regrindable", "center_cutting", "plunge_capable", "ramp_capable", "helix_capable"):
            if key in data:
                data[key] = bool(data[key])
        return ToolModel.from_dict(data)

    # ------------------------------------------------------------------ tools
    def add_tool(self, tool: Tool) -> None:
        if self.get_model(tool.model_id) is None:
            raise ToolingError(f"tool model not found: {tool.model_id}")
        self._conn.execute(
            """
            INSERT INTO tools (
                id, model_id, label, serial, location, purchased_at, status,
                regrind_count, current_diameter_mm, notes, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                model_id=excluded.model_id, label=excluded.label, serial=excluded.serial,
                location=excluded.location, purchased_at=excluded.purchased_at,
                notes=excluded.notes
            """,
            (
                tool.id,
                tool.model_id,
                tool.label,
                tool.serial,
                tool.location,
                tool.purchased_at,
                tool.status,
                tool.regrind_count,
                tool.current_diameter_mm,
                tool.notes,
                tool.created_at or _now(),
            ),
        )
        self._conn.commit()

    def get_tool(self, tool_id: str) -> Tool | None:
        row = self._conn.execute("SELECT * FROM tools WHERE id = ?", (tool_id,)).fetchone()
        return self._tool_from_row(row) if row else None

    def list_tools(self) -> list[Tool]:
        rows = self._conn.execute("SELECT * FROM tools ORDER BY id").fetchall()
        return [self._tool_from_row(row) for row in rows]

    @staticmethod
    def _tool_from_row(row: sqlite3.Row) -> Tool:
        return Tool.from_dict(dict(row))

    # ------------------------------------------------------------------ usage
    def log_usage(self, usage: ToolUsage) -> ToolUsage:
        tool = self.get_tool(usage.tool_id)
        if tool is None:
            raise ToolingError(f"tool not found: {usage.tool_id}")
        if tool.status in {"retired", "broken"}:
            raise ToolingError(f"tool {usage.tool_id} is {tool.status}; cannot log usage")
        model = self.get_model(tool.model_id)
        if model is None:
            raise ToolingError(f"model not found for tool {usage.tool_id}: {tool.model_id}")

        diameter = tool.current_diameter_mm or model.diameter_mm
        severity = severity_factor(usage, model, diameter_mm=diameter)
        increment = wear_increment(usage, model, diameter_mm=diameter)
        started_at = usage.started_at or _now()

        cursor = self._conn.execute(
            """
            INSERT INTO tool_usage (
                tool_id, job_id, operation_id, material_id, machine_id, started_at,
                cut_time_s, spindle_time_s, cut_length_mm, removed_volume_mm3,
                rpm, feed_mm_min, ae_mm, ap_mm, cooling_id, note,
                severity_factor, wear_increment
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                usage.tool_id,
                usage.job_id,
                usage.operation_id,
                usage.material_id,
                usage.machine_id,
                started_at,
                usage.cut_time_s,
                usage.spindle_time_s,
                usage.cut_length_mm,
                usage.removed_volume_mm3,
                usage.rpm,
                usage.feed_mm_min,
                usage.ae_mm,
                usage.ap_mm,
                usage.cooling_id,
                usage.note,
                severity,
                increment,
            ),
        )
        self._conn.commit()
        return replace(
            usage,
            id=_row_id(cursor),
            started_at=started_at,
            severity_factor=severity,
            wear_increment=increment,
        )

    def log_cut_result(
        self,
        tool_id: str,
        result: CutResult,
        *,
        cut_time_s: float,
        cut_length_mm: float = 0.0,
        removed_volume_mm3: float = 0.0,
        job_id: str = "",
        material_id: str = "",
        machine_id: str = "",
        operation_id: str | None = None,
        cooling_id: str = "",
        note: str = "",
        at: str = "",
    ) -> ToolUsage:
        """Log a calculator result without re-typing rpm/feed/engagement.

        ``cut_time_s``, ``cut_length_mm`` and ``removed_volume_mm3`` must come
        from the actual job (or from the simulator); the calculator supplies the
        operating point (rpm, feed, ae, ap) used for the severity factor.
        """
        usage = ToolUsage(
            id=None,
            tool_id=tool_id,
            job_id=job_id,
            operation_id=operation_id or result.operation_id,
            material_id=material_id or result.material_id,
            machine_id=machine_id,
            started_at=at,
            cut_time_s=cut_time_s,
            cut_length_mm=cut_length_mm,
            removed_volume_mm3=removed_volume_mm3,
            rpm=result.rpm,
            feed_mm_min=result.feed_mm_min,
            ae_mm=result.ae_mm,
            ap_mm=result.ap_mm,
            cooling_id=cooling_id,
            note=note,
        )
        return self.log_usage(usage)

    # ------------------------------------------------------------------ events
    def add_event(self, event: ToolEvent) -> ToolEvent:
        tool = self.get_tool(event.tool_id)
        if tool is None:
            raise ToolingError(f"tool not found: {event.tool_id}")
        at = event.at or _now()
        self._conn.execute(
            "INSERT INTO tool_events (tool_id, kind, at, note, data) VALUES (?, ?, ?, ?, ?)",
            (event.tool_id, event.kind, at, event.note, json.dumps(event.data, sort_keys=True)),
        )
        if event.kind in {"replace", "retire"}:
            self._conn.execute("UPDATE tools SET status = 'retired' WHERE id = ?", (event.tool_id,))
        elif event.kind == "breakage":
            self._conn.execute("UPDATE tools SET status = 'broken' WHERE id = ?", (event.tool_id,))
        self._conn.commit()
        return ToolEvent(id=event.id, tool_id=event.tool_id, kind=event.kind, at=at, note=event.note, data=event.data)

    def regrind(self, tool_id: str, new_diameter_mm: float, *, note: str = "", at: str = "") -> Tool:
        tool = self.get_tool(tool_id)
        if tool is None:
            raise ToolingError(f"tool not found: {tool_id}")
        model = self.get_model(tool.model_id)
        if model is None:
            raise ToolingError(f"model not found for tool {tool_id}")
        if not model.regrindable:
            raise ToolingError(f"tool model {model.id} is not regrindable")
        if model.max_regrinds and tool.regrind_count >= model.max_regrinds:
            raise ToolingError(f"tool {tool_id} already reached max regrinds ({model.max_regrinds})")
        old_diameter = tool.current_diameter_mm or model.diameter_mm
        self.add_event(
            ToolEvent(
                id=None,
                tool_id=tool_id,
                kind="regrind",
                at=at or _now(),
                note=note,
                data={"old_diameter_mm": old_diameter, "new_diameter_mm": new_diameter_mm},
            )
        )
        self._conn.execute(
            "UPDATE tools SET regrind_count = regrind_count + 1, "
            "current_diameter_mm = ?, status = 'active' WHERE id = ?",
            (new_diameter_mm, tool_id),
        )
        self._conn.commit()
        updated = self.get_tool(tool_id)
        assert updated is not None
        return updated

    def measure(self, tool_id: str, vb_mm: float | None, *, note: str = "", at: str = "") -> ToolMeasurement:
        if self.get_tool(tool_id) is None:
            raise ToolingError(f"tool not found: {tool_id}")
        at = at or _now()
        cursor = self._conn.execute(
            "INSERT INTO tool_measurements (tool_id, at, vb_mm, note) VALUES (?, ?, ?, ?)",
            (tool_id, at, vb_mm, note),
        )
        self._conn.commit()
        return ToolMeasurement(id=_row_id(cursor), tool_id=tool_id, at=at, vb_mm=vb_mm, note=note)

    # ------------------------------------------------------------------ status
    def recommendation(self, tool_id: str) -> ToolRecommendation:
        tool = self.get_tool(tool_id)
        if tool is None:
            raise ToolingError(f"tool not found: {tool_id}")
        model = self.get_model(tool.model_id)
        if model is None:
            raise ToolingError(f"model not found for tool {tool_id}")

        last_regrind = self._last_event_at(tool_id, "regrind")
        usages = self._usage_rows(tool_id, after=last_regrind)
        measurements = self._measurement_rows(tool_id, after=last_regrind)

        wear_score = sum(float(row["wear_increment"]) for row in usages)
        measured_vb = max((float(row["vb_mm"]) for row in measurements if row["vb_mm"] is not None), default=None)
        if measured_vb is not None and model.vb_limit_mm and model.vb_limit_mm > 0.0:
            wear_score = max(wear_score, measured_vb / model.vb_limit_mm)

        cut_time_s = sum(float(row["cut_time_s"]) for row in usages)
        cut_length_mm = sum(float(row["cut_length_mm"]) for row in usages)
        volume_mm3 = sum(float(row["removed_volume_mm3"]) for row in usages)
        avg_severity = sum(float(row["severity_factor"]) for row in usages) / len(usages) if usages else 1.0
        remaining_fraction = max(0.0, 1.0 - wear_score)
        remaining_life_min = None
        if model.nominal_life_min is not None:
            remaining_life_min = remaining_fraction * model.nominal_life_min / max(avg_severity, 0.1)

        status = status_from_wear(
            wear_score,
            tool_status=tool.status,
            has_life_basis=model.life_basis != "none",
        )
        last_used = max((row["started_at"] for row in usages), default=None)
        reason = (
            f"wear {wear_score * 100:.1f}% of nominal life; "
            f"{cut_time_s / 3600.0:.2f} h cutting; {len(usages)} usage events"
        )
        if measured_vb is not None and model.vb_limit_mm:
            reason += f"; measured VB {measured_vb:.3f} mm / limit {model.vb_limit_mm:.3f} mm"
        if model.life_basis == "none":
            reason = "no nominal tool life declared; wear cannot be estimated"
        return ToolRecommendation(
            tool_id=tool.id,
            model_id=model.id,
            model_name=model.name,
            status=status,
            wear_score=wear_score,
            remaining_fraction=remaining_fraction,
            remaining_life_min=remaining_life_min,
            cut_time_h=cut_time_s / 3600.0,
            cut_length_m=cut_length_mm / 1000.0,
            removed_volume_cm3=volume_mm3 / 1000.0,
            usage_count=len(usages),
            last_used=last_used,
            confidence=confidence(len(usages), len(measurements)),
            reason=reason,
            measured_vb_mm=measured_vb,
        )

    def recommendations(self) -> list[ToolRecommendation]:
        return [self.recommendation(tool.id) for tool in self.list_tools()]

    def history(self, tool_id: str) -> dict:
        if self.get_tool(tool_id) is None:
            raise ToolingError(f"tool not found: {tool_id}")
        usages = [
            dict(row)
            for row in self._conn.execute("SELECT * FROM tool_usage WHERE tool_id = ? ORDER BY started_at", (tool_id,))
        ]
        events = [
            dict(row)
            for row in self._conn.execute("SELECT * FROM tool_events WHERE tool_id = ? ORDER BY at", (tool_id,))
        ]
        measurements = [
            dict(row)
            for row in self._conn.execute("SELECT * FROM tool_measurements WHERE tool_id = ? ORDER BY at", (tool_id,))
        ]
        for event in events:
            event["data"] = json.loads(event["data"])
        return {"usages": usages, "events": events, "measurements": measurements}

    def _last_event_at(self, tool_id: str, kind: str) -> str | None:
        row = self._conn.execute(
            "SELECT MAX(at) AS at FROM tool_events WHERE tool_id = ? AND kind = ?",
            (tool_id, kind),
        ).fetchone()
        return row["at"] if row and row["at"] else None

    def _usage_rows(self, tool_id: str, *, after: str | None = None) -> list[sqlite3.Row]:
        if after:
            return self._conn.execute(
                "SELECT * FROM tool_usage WHERE tool_id = ? AND started_at > ? ORDER BY started_at",
                (tool_id, after),
            ).fetchall()
        return self._conn.execute(
            "SELECT * FROM tool_usage WHERE tool_id = ? ORDER BY started_at", (tool_id,)
        ).fetchall()

    def _measurement_rows(self, tool_id: str, *, after: str | None = None) -> list[sqlite3.Row]:
        if after:
            return self._conn.execute(
                "SELECT * FROM tool_measurements WHERE tool_id = ? AND at > ? ORDER BY at",
                (tool_id, after),
            ).fetchall()
        return self._conn.execute(
            "SELECT * FROM tool_measurements WHERE tool_id = ? ORDER BY at", (tool_id,)
        ).fetchall()


def _row_id(cursor: sqlite3.Cursor) -> int:
    """Primary key of the row just inserted by ``cursor``."""
    if cursor.lastrowid is None:
        raise ToolingError("INSERT did not return a row id")
    return int(cursor.lastrowid)
