"""CLI for the parametric machining calculator.

Examples:
    antcam-calc list tools
    antcam-calc calc --tool o_flute_2mm --material acrylic --operation slot --vc 250 --fz 0.02
    antcam-calc sheet --out machining_worksheet.csv
"""

from __future__ import annotations

import argparse
import json

from antcam_rc4.calculators.machining import calculate
from antcam_rc4.calculators.models import TaylorSpec, ToolSpec
from antcam_rc4.calculators.presets import MACHINES, MATERIALS, OPERATIONS, TOOLS
from antcam_rc4.calculators.worksheet import worksheet_rows, write_csv

_DEFAULT_SHEET_TOOLS = ("o_flute_2mm", "o_flute_3_175", "flat_3_175_2f", "ball_3_175_2f", "vbit_30", "drill_2mm")
_DEFAULT_SHEET_MATERIALS = ("wood_soft", "mdf", "acrylic", "pom", "aluminum_6061")
_DEFAULT_SHEET_OPERATIONS = ("slot", "profile", "pocket", "adaptive", "finish_ball", "vcarve", "drill")


def _tool_from_args(args: argparse.Namespace) -> ToolSpec:
    base = TOOLS.get(args.tool)
    if base is None and args.diameter is None:
        raise SystemExit(f"unknown tool preset {args.tool!r}; pass --diameter or use --tool-kind")
    kind = args.tool_kind or (base.kind if base else "flat")
    diameter = args.diameter if args.diameter is not None else (base.diameter_mm if base else None)
    flutes = args.flutes if args.flutes is not None else (base.flutes if base else 2)
    if diameter is None:
        raise SystemExit("--diameter is required for a custom tool")
    return ToolSpec(
        id=args.tool,
        name=base.name if base else f"custom {kind} D{diameter:g}",
        kind=kind,
        diameter_mm=diameter,
        flutes=flutes,
        corner_radius_mm=(
            args.corner_radius if args.corner_radius is not None else (base.corner_radius_mm if base else 0.0)
        ),
        v_angle_deg=args.v_angle if args.v_angle is not None else (base.v_angle_deg if base else None),
        tip_diameter_mm=args.tip_diameter if args.tip_diameter is not None else (base.tip_diameter_mm if base else 0.0),
        stickout_mm=args.stickout if args.stickout is not None else (base.stickout_mm if base else None),
        coating=args.coating or (base.coating if base else ""),
        notes=base.notes if base else "",
    )


def _taylor_from_args(args: argparse.Namespace) -> TaylorSpec | None:
    values = (args.taylor_n, args.taylor_v_ref, args.taylor_life_ref)
    if all(value is None for value in values):
        return None
    if any(value is None for value in values):
        raise SystemExit("Taylor needs --taylor-n, --taylor-v-ref and --taylor-life-ref together")
    return TaylorSpec(v_ref_m_min=args.taylor_v_ref, life_ref_min=args.taylor_life_ref, n=args.taylor_n)


def cmd_list(args: argparse.Namespace) -> int:
    if args.what == "materials":
        for material in MATERIALS.values():
            print(
                f"{material.id:18s} {material.family:8s} kc={material.kc_n_mm2} "
                f"mc={material.mc} Vc~{material.vc_default_m_min:g} fz~{material.fz_default_mm_tooth:g}"
            )
    elif args.what == "machines":
        for machine in MACHINES.values():
            print(
                f"{machine.id:16s} {machine.spindle_power_w:g} W "
                f"{machine.max_rpm:g} rpm {machine.max_feed_mm_min:g} mm/min "
                f"usable={machine.usable_power_w():g} W"
            )
    elif args.what == "tools":
        for tool in TOOLS.values():
            print(f"{tool.id:18s} {tool.kind:12s} D={tool.diameter_mm:g} z={tool.flutes} {tool.name}")
    elif args.what == "operations":
        for operation in OPERATIONS.values():
            print(
                f"{operation.id:14s} ae/D={operation.radial_engagement_ratio:g} "
                f"ap/D={operation.axial_engagement_ratio:g} {operation.name}"
            )
    return 0


def cmd_calc(args: argparse.Namespace) -> int:
    tool = _tool_from_args(args)
    material = MATERIALS[args.material]
    machine = MACHINES[args.machine]
    operation = OPERATIONS[args.operation]
    taylor = _taylor_from_args(args)
    result = calculate(
        tool,
        material,
        machine,
        operation,
        vc_m_min=args.vc,
        fz_mm_tooth=args.fz,
        feed_mm_min=args.feed,
        rpm=args.rpm,
        ae_mm=args.ae,
        ap_mm=args.ap,
        target_hm_mm=args.target_hm,
        scallop_mm=args.scallop,
        taylor=taylor,
        deflection_force_n=args.deflection_force,
        youngs_modulus_mpa=args.youngs_modulus,
    )
    if args.json:
        print(json.dumps(result.to_dict(), indent=2, ensure_ascii=False))
        return 0
    print(f"tool      {tool.id} ({tool.kind}, D={tool.diameter_mm:g} mm, z={tool.flutes})")
    print(f"material  {material.id} ({material.family})")
    print(f"operation {operation.id}")
    print(f"rpm       {result.rpm:.0f}")
    print(f"feed      {result.feed_mm_min:.1f} mm/min")
    print(f"fz        {result.fz_mm_tooth:.5f} mm/tooth")
    print(f"hm        {result.hm_max_mm:.5f} mm")
    print(f"ae x ap   {result.ae_mm:.4f} x {result.ap_mm:.4f} mm")
    print(f"Vc eff    {result.vc_effective_m_min:.1f} m/min")
    print(f"MRR       {result.mrr_mm3_min:.1f} mm3/min")
    if result.fc_n is not None:
        print(f"Fc        {result.fc_n:.1f} N")
        print(f"power     {result.power_w:.1f} W (ok={result.power_ok})")
    if result.scallop_mm is not None:
        print(f"scallop   {result.scallop_mm:.5f} mm")
    if result.taylor_life_min is not None:
        print(f"Taylor    {result.taylor_life_min:.1f} min")
    if result.deflection_mm is not None:
        print(f"deflect   {result.deflection_mm:.5f} mm")
    if result.warnings:
        print("\nwarnings:")
        for warning in result.warnings:
            print(f"  - {warning}")
    if result.assumptions:
        print("\nassumptions:")
        for assumption in result.assumptions:
            print(f"  - {assumption}")
    return 0


def cmd_sheet(args: argparse.Namespace) -> int:
    tool_ids = [item.strip() for item in args.tools.split(",") if item.strip()]
    material_ids = [item.strip() for item in args.materials.split(",") if item.strip()]
    operation_ids = [item.strip() for item in args.operations.split(",") if item.strip()]
    vc_values = [float(item) for item in args.vc.split(",") if item.strip()]
    fz_values = [float(item) for item in args.fz.split(",") if item.strip()]
    tools = [TOOLS[tool_id] for tool_id in tool_ids]
    materials = [MATERIALS[material_id] for material_id in material_ids]
    operations = [OPERATIONS[operation_id] for operation_id in operation_ids]
    machine = MACHINES[args.machine]
    taylor = _taylor_from_args(args)
    rows = worksheet_rows(
        tools,
        materials,
        operations,
        machine,
        vc_values=vc_values,
        fz_values=fz_values,
        taylor=taylor,
    )
    write_csv(args.out, rows)
    print(f"Wrote {len(rows)} rows to {args.out}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="antcam-calc", description="Parametric machining calculator")
    sub = parser.add_subparsers(dest="command", required=True)

    listing = sub.add_parser("list", help="list presets")
    listing.add_argument("what", choices=["materials", "machines", "tools", "operations"])
    listing.set_defaults(func=cmd_list)

    calc = sub.add_parser("calc", help="calculate one parameter set")
    calc.add_argument("--tool", default="flat_3_175_2f")
    calc.add_argument(
        "--tool-kind",
        choices=["flat", "ball", "bull", "vbit", "drill", "o_flute", "compression", "t_slot", "thread_mill"],
    )
    calc.add_argument("--diameter", type=float)
    calc.add_argument("--flutes", type=int)
    calc.add_argument("--corner-radius", type=float)
    calc.add_argument("--v-angle", type=float)
    calc.add_argument("--tip-diameter", type=float)
    calc.add_argument("--stickout", type=float)
    calc.add_argument("--coating", default="")
    calc.add_argument("--material", default="aluminum_6061", choices=sorted(MATERIALS))
    calc.add_argument("--machine", default="hobby_150w", choices=sorted(MACHINES))
    calc.add_argument("--operation", default="pocket", choices=sorted(OPERATIONS))
    calc.add_argument("--vc", type=float)
    calc.add_argument("--fz", type=float)
    calc.add_argument("--feed", type=float)
    calc.add_argument("--rpm", type=float)
    calc.add_argument("--ae", type=float)
    calc.add_argument("--ap", type=float)
    calc.add_argument("--target-hm", type=float)
    calc.add_argument("--scallop", type=float)
    calc.add_argument("--taylor-n", type=float)
    calc.add_argument("--taylor-v-ref", type=float)
    calc.add_argument("--taylor-life-ref", type=float)
    calc.add_argument("--deflection-force", type=float)
    calc.add_argument("--youngs-modulus", type=float, default=600_000.0)
    calc.add_argument("--json", action="store_true")
    calc.set_defaults(func=cmd_calc)

    sheet = sub.add_parser("sheet", help="generate a parametric CSV worksheet")
    sheet.add_argument("--tools", default=",".join(_DEFAULT_SHEET_TOOLS))
    sheet.add_argument("--materials", default=",".join(_DEFAULT_SHEET_MATERIALS))
    sheet.add_argument("--operations", default=",".join(_DEFAULT_SHEET_OPERATIONS))
    sheet.add_argument("--machine", default="hobby_150w", choices=sorted(MACHINES))
    sheet.add_argument("--vc", default="150,300,450")
    sheet.add_argument("--fz", default="0.01,0.02,0.03")
    sheet.add_argument("--out", default="machining_worksheet.csv")
    sheet.add_argument("--taylor-n", type=float)
    sheet.add_argument("--taylor-v-ref", type=float)
    sheet.add_argument("--taylor-life-ref", type=float)
    sheet.set_defaults(func=cmd_sheet)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return int(args.func(args))
