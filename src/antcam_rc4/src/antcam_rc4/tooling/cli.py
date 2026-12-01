"""CLI for the tool lifecycle registry.

Examples:
    antcam-tool init
    antcam-tool add-model --id o_flute_2mm --name "2 mm O-flute" --kind o_flute --diameter 2 --flutes 1 --life-min 120
    antcam-tool add-tool --id T-0001 --model o_flute_2mm --label "O-flute #1"
    antcam-tool log-use --tool T-0001 --material acrylic --operation slot --cut-time-min 12 --cut-length-mm 800
    antcam-tool recommend --all
"""

from __future__ import annotations

import argparse
import csv
import json
import os
from pathlib import Path

from antcam_rc4.tooling.models import Tool, ToolEvent, ToolModel, ToolUsage
from antcam_rc4.tooling.store import ToolingError, ToolStore


def default_db_path() -> Path:
    env = os.environ.get("ANTCAM_TOOL_DB")
    if env:
        return Path(env)
    return Path.home() / ".antcam" / "tools.db"


def _open(args: argparse.Namespace) -> ToolStore:
    return ToolStore(args.db)


def _print_recommendation(rec) -> None:
    print(
        f"{rec.tool_id:12s} {rec.status:13s} wear={rec.wear_score * 100:6.1f}% "
        f"remaining={rec.remaining_fraction * 100:6.1f}% "
        f"cut_h={rec.cut_time_h:7.2f} "
        f"life_min={('-' if rec.remaining_life_min is None else f'{rec.remaining_life_min:.1f}'):>7s} "
        f"conf={rec.confidence:6s} {rec.reason}"
    )


def cmd_init(args: argparse.Namespace) -> int:
    with _open(args):
        pass
    print(f"Initialized tool registry: {args.db}")
    return 0


def cmd_add_model(args: argparse.Namespace) -> int:
    model = ToolModel(
        id=args.id,
        name=args.name,
        kind=args.kind,
        diameter_mm=args.diameter,
        flutes=args.flutes,
        material=args.material,
        coating=args.coating,
        vendor=args.vendor,
        part_number=args.part_number,
        cost=args.cost,
        currency=args.currency,
        corner_radius_mm=args.corner_radius,
        v_angle_deg=args.v_angle,
        tip_diameter_mm=args.tip_diameter,
        flute_length_mm=args.flute_length,
        stickout_mm=args.stickout,
        center_cutting=args.center_cutting,
        plunge_capable=args.plunge_capable,
        ramp_capable=args.ramp_capable,
        helix_capable=args.helix_capable,
        max_ramp_angle_deg=args.max_ramp_angle,
        max_axial_engagement_mm=args.max_axial_engagement,
        max_radial_engagement_mm=args.max_radial_engagement,
        chip_evacuation=args.chip_evacuation,
        nominal_life_min=args.life_min,
        nominal_life_mm=args.life_mm,
        nominal_life_mm3=args.life_mm3,
        vb_limit_mm=args.vb_limit,
        regrindable=args.regrindable,
        max_regrinds=args.max_regrinds,
        source_id=args.source_id,
        notes=args.notes,
    )
    with _open(args) as store:
        store.add_model(model)
    print(f"Saved model: {model.id} ({model.life_basis})")
    return 0


def cmd_add_tool(args: argparse.Namespace) -> int:
    tool = Tool(
        id=args.id,
        model_id=args.model,
        label=args.label,
        serial=args.serial,
        location=args.location,
        purchased_at=args.purchased_at,
        current_diameter_mm=args.diameter,
        notes=args.notes,
    )
    with _open(args) as store:
        store.add_tool(tool)
    print(f"Saved tool: {tool.id} -> {tool.model_id}")
    return 0


def cmd_models(args: argparse.Namespace) -> int:
    with _open(args) as store:
        models = store.list_models()
    for model in models:
        life = (
            f"life_min={model.nominal_life_min}"
            if model.nominal_life_min
            else f"life_mm={model.nominal_life_mm}"
            if model.nominal_life_mm
            else f"life_mm3={model.nominal_life_mm3}"
            if model.nominal_life_mm3
            else "life=none"
        )
        print(
            f"{model.id:26s} {model.kind:12s} D={model.diameter_mm:g} z={model.flutes} "
            f"coating={model.coating or '-':8s} {life}"
        )
    print(f"\n{len(models)} models")
    return 0


def cmd_tools(args: argparse.Namespace) -> int:
    with _open(args) as store:
        tools = store.list_tools()
        recs = {rec.tool_id: rec for rec in store.recommendations()}
    for tool in tools:
        rec = recs[tool.id]
        print(
            f"{tool.id:12s} {tool.model_id:24s} {tool.status:9s} {rec.status:13s} "
            f"wear={rec.wear_score * 100:6.1f}% cut_h={rec.cut_time_h:7.2f} "
            f"label={tool.label or '-'}"
        )
    print(f"\n{len(tools)} tools")
    return 0


def cmd_log_use(args: argparse.Namespace) -> int:
    cut_time_s = args.cut_time_s or ((args.cut_time_min or 0.0) * 60.0)
    if cut_time_s <= 0.0 and args.cut_length_mm <= 0.0 and args.volume_mm3 <= 0.0:
        raise SystemExit("provide at least --cut-time-min/s, --cut-length-mm or --volume-mm3")
    usage = ToolUsage(
        id=None,
        tool_id=args.tool,
        job_id=args.job,
        operation_id=args.operation,
        material_id=args.material,
        machine_id=args.machine,
        started_at=args.at,
        cut_time_s=cut_time_s,
        spindle_time_s=(args.spindle_time_min or 0.0) * 60.0,
        cut_length_mm=args.cut_length_mm,
        removed_volume_mm3=args.volume_mm3,
        rpm=args.rpm,
        feed_mm_min=args.feed,
        ae_mm=args.ae,
        ap_mm=args.ap,
        cooling_id=args.cooling,
        note=args.note,
    )
    with _open(args) as store:
        saved = store.log_usage(usage)
        rec = store.recommendation(args.tool)
    print(f"logged usage {saved.id}: severity={saved.severity_factor:.3f} wear+={saved.wear_increment * 100:.3f}%")
    _print_recommendation(rec)
    return 0


def cmd_recommend(args: argparse.Namespace) -> int:
    with _open(args) as store:
        if args.all:
            recs = store.recommendations()
        else:
            if not args.tool:
                raise SystemExit("pass --tool or --all")
            recs = [store.recommendation(args.tool)]
    for rec in recs:
        _print_recommendation(rec)
    return 0


def cmd_history(args: argparse.Namespace) -> int:
    with _open(args) as store:
        history = store.history(args.tool)
    print(json.dumps(history, indent=2, ensure_ascii=False))
    return 0


def cmd_regrind(args: argparse.Namespace) -> int:
    with _open(args) as store:
        tool = store.regrind(args.tool, args.new_diameter, note=args.note, at=args.at)
        rec = store.recommendation(args.tool)
    print(f"reground {tool.id}; regrind_count={tool.regrind_count} diameter={tool.current_diameter_mm}")
    _print_recommendation(rec)
    return 0


def cmd_measure(args: argparse.Namespace) -> int:
    with _open(args) as store:
        measurement = store.measure(args.tool, args.vb, note=args.note, at=args.at)
        rec = store.recommendation(args.tool)
    print(f"measurement {measurement.id}: VB={measurement.vb_mm} mm")
    _print_recommendation(rec)
    return 0


def cmd_event(args: argparse.Namespace) -> int:
    with _open(args) as store:
        store.add_event(
            ToolEvent(
                id=None,
                tool_id=args.tool,
                kind=args.kind,
                at=args.at,
                note=args.note,
                data={},
            )
        )
        rec = store.recommendation(args.tool)
    _print_recommendation(rec)
    return 0


def cmd_export(args: argparse.Namespace) -> int:
    with _open(args) as store:
        recs = store.recommendations()
    path = Path(args.out)
    path.parent.mkdir(parents=True, exist_ok=True)
    fields = list(recs[0].to_dict()) if recs else []
    with path.open("w", newline="", encoding="utf-8") as handle:
        if fields:
            writer = csv.DictWriter(handle, fieldnames=fields)
            writer.writeheader()
            for rec in recs:
                writer.writerow(rec.to_dict())
    print(f"Wrote {len(recs)} tool recommendations to {path}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="antcam-tool", description="Tool lifecycle registry")
    parser.add_argument("--db", type=Path, default=default_db_path(), help="SQLite tool database")
    sub = parser.add_subparsers(dest="command", required=True)

    init = sub.add_parser("init", help="create the tool database")
    init.set_defaults(func=cmd_init)

    add_model = sub.add_parser("add-model", help="add a tool model/catalog entry")
    add_model.add_argument("--id", required=True)
    add_model.add_argument("--name", required=True)
    add_model.add_argument("--kind", required=True)
    add_model.add_argument("--diameter", type=float, required=True)
    add_model.add_argument("--flutes", type=int, required=True)
    add_model.add_argument("--material", default="")
    add_model.add_argument("--coating", default="")
    add_model.add_argument("--vendor", default="")
    add_model.add_argument("--part-number", default="")
    add_model.add_argument("--cost", type=float)
    add_model.add_argument("--currency", default="EUR")
    add_model.add_argument("--corner-radius", type=float, default=0.0)
    add_model.add_argument("--v-angle", type=float)
    add_model.add_argument("--tip-diameter", type=float, default=0.0)
    add_model.add_argument("--flute-length", type=float)
    add_model.add_argument("--stickout", type=float)
    add_model.add_argument("--center-cutting", action="store_true")
    add_model.add_argument("--plunge-capable", action="store_true")
    add_model.add_argument("--ramp-capable", action=argparse.BooleanOptionalAction, default=True)
    add_model.add_argument("--helix-capable", action="store_true")
    add_model.add_argument("--max-ramp-angle", type=float, default=10.0)
    add_model.add_argument("--max-axial-engagement", type=float)
    add_model.add_argument("--max-radial-engagement", type=float)
    add_model.add_argument("--chip-evacuation", default="unknown")
    add_model.add_argument("--life-min", type=float)
    add_model.add_argument("--life-mm", type=float)
    add_model.add_argument("--life-mm3", type=float)
    add_model.add_argument("--vb-limit", type=float, default=0.3)
    add_model.add_argument("--regrindable", action="store_true")
    add_model.add_argument("--max-regrinds", type=int, default=0)
    add_model.add_argument("--source-id", default=None)
    add_model.add_argument("--notes", default="")
    add_model.set_defaults(func=cmd_add_model)

    add_tool = sub.add_parser("add-tool", help="add a physical tool instance")
    add_tool.add_argument("--id", required=True, help="unique physical ID, e.g. T-0001")
    add_tool.add_argument("--model", required=True)
    add_tool.add_argument("--label", default="")
    add_tool.add_argument("--serial", default="")
    add_tool.add_argument("--location", default="")
    add_tool.add_argument("--purchased-at", default="")
    add_tool.add_argument("--diameter", type=float)
    add_tool.add_argument("--notes", default="")
    add_tool.set_defaults(func=cmd_add_tool)

    models = sub.add_parser("models", help="list tool models")
    models.set_defaults(func=cmd_models)

    tools = sub.add_parser("tools", help="list physical tools and wear")
    tools.set_defaults(func=cmd_tools)

    log_use = sub.add_parser("log-use", help="log a cutting interval")
    log_use.add_argument("--tool", required=True)
    log_use.add_argument("--job", default="")
    log_use.add_argument("--operation", default="")
    log_use.add_argument("--material", default="")
    log_use.add_argument("--machine", default="")
    log_use.add_argument("--cut-time-min", type=float, default=0.0)
    log_use.add_argument("--cut-time-s", type=float, default=0.0)
    log_use.add_argument("--spindle-time-min", type=float, default=0.0)
    log_use.add_argument("--cut-length-mm", type=float, default=0.0)
    log_use.add_argument("--volume-mm3", type=float, default=0.0)
    log_use.add_argument("--rpm", type=float)
    log_use.add_argument("--feed", type=float)
    log_use.add_argument("--ae", type=float)
    log_use.add_argument("--ap", type=float)
    log_use.add_argument("--cooling", default="")
    log_use.add_argument("--note", default="")
    log_use.add_argument("--at", default="")
    log_use.set_defaults(func=cmd_log_use)

    recommend = sub.add_parser("recommend", help="show tool status/replacement advice")
    recommend.add_argument("--tool")
    recommend.add_argument("--all", action="store_true")
    recommend.set_defaults(func=cmd_recommend)

    history = sub.add_parser("history", help="show usage/events/measurements")
    history.add_argument("--tool", required=True)
    history.set_defaults(func=cmd_history)

    regrind = sub.add_parser("regrind", help="record a regrind and reset the wear epoch")
    regrind.add_argument("--tool", required=True)
    regrind.add_argument("--new-diameter", type=float, required=True)
    regrind.add_argument("--note", default="")
    regrind.add_argument("--at", default="")
    regrind.set_defaults(func=cmd_regrind)

    measure = sub.add_parser("measure", help="record a VB wear measurement")
    measure.add_argument("--tool", required=True)
    measure.add_argument("--vb", type=float, required=True)
    measure.add_argument("--note", default="")
    measure.add_argument("--at", default="")
    measure.set_defaults(func=cmd_measure)

    event = sub.add_parser("event", help="record replacement/retirement/breakage")
    event.add_argument("--tool", required=True)
    event.add_argument("--kind", required=True, choices=["replace", "retire", "breakage", "note"])
    event.add_argument("--note", default="")
    event.add_argument("--at", default="")
    event.set_defaults(func=cmd_event)

    export = sub.add_parser("export", help="export tool recommendations to CSV")
    export.add_argument("--out", default="tool_recommendations.csv")
    export.set_defaults(func=cmd_export)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return int(args.func(args))
    except ToolingError as exc:
        print(f"error: {exc}")
        return 2
