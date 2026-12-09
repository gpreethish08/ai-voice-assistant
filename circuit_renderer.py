"""Deterministic circuit schematic renderer using schemdraw SVG backend."""

from __future__ import annotations

import math
import re
from typing import Any

import schemdraw
import schemdraw.elements as elm
import schemdraw.logic as logic

schemdraw.use("svg")
schemdraw.svgconfig.text = "text"

GROUND_NAMES = {"gnd", "ground", "0", "vss", "vee", "com"}

TYPE_LABELS = {
    "resistor": "Resistor",
    "capacitor": "Capacitor",
    "inductor": "Inductor",
    "diode": "Diode",
    "led": "LED",
    "voltage_dc": "DC Voltage Source",
    "voltage_ac": "AC Voltage Source",
    "current": "Current Source",
    "bjt_npn": "NPN Transistor",
    "bjt_pnp": "PNP Transistor",
    "nmos": "NMOS Transistor",
    "pmos": "PMOS Transistor",
    "opamp": "Op-Amp",
    "and": "AND Gate",
    "nand": "NAND Gate",
    "or": "OR Gate",
    "nor": "NOR Gate",
    "xor": "XOR Gate",
    "xnor": "XNOR Gate",
    "not": "NOT Gate",
    "transformer": "Transformer",
    "ground": "Ground",
}


def _norm_type(raw_type: str | None) -> str:
    t = re.sub(r"[^a-z0-9_]+", "_", (raw_type or "resistor").strip().lower()).strip("_")
    aliases = {
        "r": "resistor",
        "res": "resistor",
        "c": "capacitor",
        "cap": "capacitor",
        "l": "inductor",
        "ind": "inductor",
        "d": "diode",
        "zener": "diode",
        "light_emitting_diode": "led",
        "v": "voltage_dc",
        "vdc": "voltage_dc",
        "dc_source": "voltage_dc",
        "voltage": "voltage_dc",
        "battery": "voltage_dc",
        "source_v": "voltage_dc",
        "vac": "voltage_ac",
        "ac_source": "voltage_ac",
        "source_ac": "voltage_ac",
        "source_sin": "voltage_ac",
        "sine_source": "voltage_ac",
        "i": "current",
        "idc": "current",
        "current_source": "current",
        "npn": "bjt_npn",
        "bjt": "bjt_npn",
        "transistor": "bjt_npn",
        "transistor_npn": "bjt_npn",
        "pnp": "bjt_pnp",
        "transistor_pnp": "bjt_pnp",
        "mosfet": "nmos",
        "n_mos": "nmos",
        "nfet": "nmos",
        "p_mos": "pmos",
        "pfet": "pmos",
        "op_amp": "opamp",
        "nand_gate": "nand",
        "and_gate": "and",
        "or_gate": "or",
        "nor_gate": "nor",
        "xor_gate": "xor",
        "xnor_gate": "xnor",
        "not_gate": "not",
        "inverter": "not",
        "xfmr": "transformer",
        "gnd": "ground",
    }
    return aliases.get(t, t if t in TYPE_LABELS else "resistor")


def _comp_label(comp: dict[str, Any], default_id: str = "") -> str:
    label = str(comp.get("label") or comp.get("id") or default_id).strip()
    value = str(comp.get("value") or "").strip()
    if label and value and value.lower() not in label.lower():
        return f"{label}\n{value}"
    return label or value


def _extract_nodes(comp: dict[str, Any]) -> list[str]:
    nodes = comp.get("nodes")
    if isinstance(nodes, list) and nodes:
        return [str(n).strip() for n in nodes if str(n).strip()]
    conns = comp.get("connections")
    if isinstance(conns, dict) and conns:
        return [f"{k}:{v}" for k, v in conns.items() if str(v).strip()]
    if isinstance(conns, list) and conns:
        return [str(n).strip() for n in conns if str(n).strip()]
    out = []
    for k in ("from", "to", "a", "b"):
        if comp.get(k):
            out.append(str(comp[k]).strip())
    return out


def normalize_circuit_spec(raw_spec: dict[str, Any]) -> dict[str, Any]:
    """Normalize circuit_spec JSON into clean components list + netlist summary."""
    title = str(raw_spec.get("title") or "Circuit Diagram").strip()
    topology = str(raw_spec.get("topology") or "general").strip().lower()
    raw_comps = raw_spec.get("components")
    if not isinstance(raw_comps, list):
        raw_comps = []

    components: list[dict[str, Any]] = []
    netlist: list[str] = []
    for idx, item in enumerate(raw_comps, 1):
        if not isinstance(item, dict):
            continue
        ctype = _norm_type(str(item.get("type") or ""))
        if ctype == "ground":
            continue
        cid = str(item.get("id") or item.get("label") or f"U{idx}").strip()
        label = str(item.get("label") or cid).strip()
        value = str(item.get("value") or "").strip()
        nodes = _extract_nodes(item)
        comp = {
            "id": cid,
            "type": ctype,
            "label": label,
            "value": value,
            "nodes": nodes,
            "connections": item.get("connections") if isinstance(item.get("connections"), dict) else None,
        }
        components.append(comp)
        kind_name = TYPE_LABELS.get(ctype, ctype)
        val_part = f", {value}" if value else ""
        node_str = " — ".join(nodes) if nodes else "connected"
        netlist.append(f"{label} ({kind_name}{val_part}): {node_str}")

    return {
        "title": title,
        "topology": topology,
        "components": components,
        "netlist": netlist,
    }


def _find_by_types(comps: list[dict[str, Any]], *types: str) -> list[dict[str, Any]]:
    tset = set(types)
    return [c for c in comps if c["type"] in tset]


def _make_two_term(ctype: str) -> Any:
    mapping = {
        "resistor": elm.Resistor,
        "capacitor": elm.Capacitor,
        "inductor": elm.Inductor2,
        "diode": elm.Diode,
        "led": elm.LED,
        "voltage_dc": elm.SourceV,
        "voltage_ac": elm.SourceSin,
        "current": elm.SourceI,
    }
    cls = mapping.get(ctype, elm.Resistor)
    if ctype == "inductor":
        return elm.Inductor2(loops=3)
    return cls()


def _detect_topology(spec: dict[str, Any]) -> str:
    topo = spec["topology"]
    comps = spec["components"]
    types = [c["type"] for c in comps]

    if topo in {"common_emitter", "full_wave_rectifier", "series_loop", "voltage_divider", "opamp_inverting", "opamp_noninverting", "logic_circuit"}:
        # Guard against mismatched label vs components
        if topo == "common_emitter" and not ("bjt_npn" in types or "bjt_pnp" in types or "nmos" in types):
            pass
        elif topo == "full_wave_rectifier" and types.count("diode") < 2:
            pass
        else:
            return topo

    if "bjt_npn" in types and len(comps) >= 3:
        return "common_emitter"
    if types.count("diode") >= 4 and ("voltage_ac" in types or "transformer" in types):
        return "full_wave_rectifier"
    if "opamp" in types:
        return "opamp_inverting"
    if any(t in {"and", "nand", "or", "nor", "xor", "xnor", "not"} for t in types):
        return "logic_circuit"
    if all(t in {"resistor", "capacitor", "inductor", "diode", "led", "voltage_dc", "voltage_ac", "current"} for t in types) and 2 <= len(comps) <= 6:
        # Single closed loop heuristic: distinct non-ground nodes <= len(comps)
        return "series_loop"
    return "general"


def _draw_series_loop(d: schemdraw.Drawing, comps: list[dict[str, Any]]) -> None:
    sources = _find_by_types(comps, "voltage_dc", "voltage_ac", "current")
    passives = [c for c in comps if c not in sources]
    src = sources[0] if sources else None

    if src and not passives:
        passives = [src]
        src = None

    # Bottom-left origin (0, 0) with Ground
    d.push()
    d += elm.Ground()
    d.pop()

    if src:
        d += _make_two_term(src["type"]).up().label(_comp_label(src), loc="top")
    else:
        d += elm.Line().up()
        d.push()
        d += elm.Dot(open=True).label("Vin+", loc="left")
        d.pop()

    if len(passives) == 1:
        p0 = passives[0]
        d += elm.Line().right()
        d += _make_two_term(p0["type"]).down().label(_comp_label(p0), loc="bottom")
        d += elm.Line().left()
        return

    # Place passive components across top rail and final passive down the right side
    top_items = passives[:-1]
    right_item = passives[-1]
    for item in top_items:
        d += _make_two_term(item["type"]).right().label(_comp_label(item), loc="top")
    d += _make_two_term(right_item["type"]).down().label(_comp_label(right_item), loc="bottom")
    d += elm.Line().left(d.unit * len(top_items))


def _draw_voltage_divider(d: schemdraw.Drawing, comps: list[dict[str, Any]]) -> None:
    sources = _find_by_types(comps, "voltage_dc", "voltage_ac")
    loads = [c for c in comps if c not in sources]
    src = sources[0] if sources else {"type": "voltage_dc", "label": "Vin", "value": ""}
    r1 = loads[0] if len(loads) >= 1 else {"type": "resistor", "label": "R1", "value": ""}
    r2 = loads[1] if len(loads) >= 2 else {"type": "resistor", "label": "R2", "value": ""}

    d.push()
    d += elm.Ground()
    d.pop()
    d += _make_two_term(src["type"]).up(d.unit * 2).label(_comp_label(src), loc="top")
    d += elm.Line().right()
    d += _make_two_term(r1["type"]).down().label(_comp_label(r1), loc="top")
    d += elm.Dot()
    d.push()
    d += elm.Line().right(d.unit * 0.8)
    d += elm.Dot(open=True).label("Vout", loc="right")
    d.pop()
    d += _make_two_term(r2["type"]).down().label(_comp_label(r2), loc="top")
    d += elm.Line().left()


def _pick_resistor_by_role(resistors: list[dict[str, Any]], hints: tuple[str, ...], fallback_idx: int) -> dict[str, Any] | None:
    for r in resistors:
        name = (r["label"] + " " + r["id"]).lower()
        if any(h in name for h in hints):
            return r
    return resistors[fallback_idx] if fallback_idx < len(resistors) else None


def _draw_common_emitter(d: schemdraw.Drawing, comps: list[dict[str, Any]]) -> None:
    resistors = _find_by_types(comps, "resistor")
    caps = _find_by_types(comps, "capacitor")
    bjts = _find_by_types(comps, "bjt_npn", "bjt_pnp")
    q1 = bjts[0] if bjts else {"label": "Q1", "value": "NPN"}

    r1 = _pick_resistor_by_role(resistors, ("r1", "rb1", "bias1"), 0) or {"label": "R1", "value": ""}
    r2 = _pick_resistor_by_role(resistors, ("r2", "rb2", "bias2"), 1) or {"label": "R2", "value": ""}
    rc = _pick_resistor_by_role(resistors, ("rc", "col"), 2) or {"label": "Rc", "value": ""}
    re_res = _pick_resistor_by_role(resistors, ("re", "emit"), 3) or {"label": "Re", "value": ""}

    cin = caps[0] if len(caps) >= 1 else {"label": "Cin", "value": ""}
    cout = caps[1] if len(caps) >= 2 else {"label": "Cout", "value": ""}
    ce = caps[2] if len(caps) >= 3 else None

    # Transistor placed at right-center
    q = d.add(elm.BjtNpn(circle=True).at((4.5, 0)).label(_comp_label(q1), loc="right"))
    base_pt = q.absanchors["base"]
    col_pt = q.absanchors["collector"]
    emit_pt = q.absanchors["emitter"]

    # Base divider & Cin
    d.add(elm.Line().at(base_pt).left(1.4))
    b_node = d.here
    d.add(elm.Dot().at(b_node))

    # Top bias resistor R1 to Vcc rail (y = 3.2)
    d.add(elm.Resistor().at(b_node).up(2.8).label(_comp_label(r1), loc="top"))
    vcc_left = d.here
    d.add(elm.Dot().at(vcc_left))

    # Bottom bias resistor R2 to ground rail (y = -3.0)
    d.add(elm.Resistor().at(b_node).down(2.8).label(_comp_label(r2), loc="bottom"))
    gnd_left = d.here
    d.add(elm.Ground().at(gnd_left))

    # Input capacitor Cin -> Vin
    d.add(elm.Capacitor().at(b_node).left(2.0).label(_comp_label(cin), loc="top"))
    d.add(elm.Dot(open=True).label("Vin", loc="left"))

    # Collector resistor Rc to Vcc rail
    d.add(elm.Line().at(col_pt).up(0.4))
    c_node = d.here
    d.add(elm.Dot().at(c_node))
    rc_len = max(1.2, vcc_left[1] - c_node[1])
    d.add(elm.Resistor().at(c_node).up(rc_len).label(_comp_label(rc), loc="top"))
    vcc_right = d.here
    d.add(elm.Line().at(vcc_left).to(vcc_right))
    d.add(elm.Dot(open=True).at((vcc_right[0], vcc_right[1] + 0.01)).label("+Vcc", loc="top"))

    # Output capacitor Cout -> Vout
    d.add(elm.Capacitor().at(c_node).right(2.0).label(_comp_label(cout), loc="top"))
    d.add(elm.Dot(open=True).label("Vout", loc="right"))

    # Emitter resistor Re -> GND
    d.add(elm.Line().at(emit_pt).down(0.3))
    e_node = d.here
    re_len = max(1.2, e_node[1] - gnd_left[1])
    d.add(elm.Resistor().at(e_node).down(re_len).label(_comp_label(re_res), loc="top"))
    d.add(elm.Ground())

    if ce:
        d.add(elm.Dot().at(e_node))
        d.add(elm.Line().at(e_node).right(1.6))
        ce_top = d.here
        d.add(elm.Capacitor().at(ce_top).down(re_len).label(_comp_label(ce), loc="bottom"))
        d.add(elm.Ground())


def _draw_full_wave_bridge(d: schemdraw.Drawing, comps: list[dict[str, Any]]) -> None:
    sources = _find_by_types(comps, "voltage_ac", "voltage_dc")
    diodes = _find_by_types(comps, "diode")
    caps = _find_by_types(comps, "capacitor")
    loads = _find_by_types(comps, "resistor")

    src = sources[0] if sources else {"type": "voltage_ac", "label": "Vac", "value": ""}
    d_labels = [_comp_label(diodes[i], f"D{i+1}") for i in range(4)] if len(diodes) >= 4 else [f"D{i+1}" for i in range(4)]
    rl = loads[0] if loads else {"label": "RL", "value": ""}
    cf = caps[0] if caps else None

    # AC Source on the left
    d.add(elm.SourceSin().at((0, -1.5)).up(3.0).label(_comp_label(src), loc="left"))
    top_ac = d.here
    d.add(elm.Line().at(top_ac).to((2.2, 1.5)))
    d.add(elm.Line().at((0, -1.5)).to((2.2, -1.5)))

    # Bridge diamond centered at (4.2, 0), vertices:
    # left=(2.6, 0) -- wait: top=(4.2, 1.6), bottom=(4.2, -1.6), left=(2.6, 0), right=(5.8, 0)
    # Wait: AC connects to top and bottom, DC+ comes from right, DC- from left!
    # Standard clear layout: AC feeds TOP (4.2, 1.6) and BOTTOM (4.2, -1.6);
    # LEFT (2.6, 0) is -Vout (GND), RIGHT (5.8, 0) is +Vout!
    top_v = (4.2, 1.6)
    bot_v = (4.2, -1.6)
    left_v = (2.6, 0.0)
    right_v = (5.8, 0.0)

    d.add(elm.Line().at((2.2, 1.5)).to(top_v))
    d.add(elm.Dot().at(top_v))
    d.add(elm.Line().at((2.2, -1.5)).to(bot_v))
    d.add(elm.Dot().at(bot_v))

    # Diodes oriented so current enters right_v (+Vout) and leaves left_v (GND):
    # Top->Right (D1), Bottom->Right (D2), Left->Top (D3), Left->Bottom (D4)
    d.add(elm.Diode().at(top_v).to(right_v).label(d_labels[0], loc="top"))
    d.add(elm.Diode().at(bot_v).to(right_v).label(d_labels[1], loc="bottom"))
    d.add(elm.Diode().at(left_v).to(top_v).label(d_labels[2], loc="top"))
    d.add(elm.Diode().at(left_v).to(bot_v).label(d_labels[3], loc="bottom"))

    d.add(elm.Dot().at(right_v))
    d.add(elm.Dot().at(left_v))

    # Output DC+ rail and Ground return rail
    d.add(elm.Line().at(right_v).to((8.2, 0.0)))
    d.add(elm.Line().at((8.2, 0.0)).to((8.2, 1.4)))
    out_top = (8.2, 1.4)

    d.add(elm.Line().at(left_v).to((1.6, 0.0)))
    d.add(elm.Line().at((1.6, 0.0)).to((1.6, -2.5)))
    d.add(elm.Ground().at((1.6, -2.5)))
    d.add(elm.Line().at((1.6, -2.5)).to((8.2, -2.5)))
    out_bot = (8.2, -2.5)

    if cf:
        d.add(elm.Dot().at((6.9, 1.4)))
        d.add(elm.Line().at((6.9, 1.4)).to((8.2, 1.4)))
        d.add(elm.Line().at(out_top).to((6.9, 1.4)))
        d.add(elm.Capacitor().at((6.9, 1.4)).to((6.9, -2.5)).label(_comp_label(cf), loc="top"))
        d.add(elm.Dot().at((6.9, -2.5)))

    d.add(elm.Resistor().at(out_top).to(out_bot).label(_comp_label(rl), loc="top"))
    d.add(elm.Line().at(out_top).right(0.9))
    d.add(elm.Dot(open=True).label("+Vout", loc="right"))
    d.add(elm.Line().at(out_bot).right(0.9))
    d.add(elm.Dot(open=True).label("- (GND)", loc="right"))


def _draw_opamp_inverting(d: schemdraw.Drawing, comps: list[dict[str, Any]]) -> None:
    opamps = _find_by_types(comps, "opamp")
    resistors = _find_by_types(comps, "resistor")
    op_comp = opamps[0] if opamps else {"label": "U1", "value": "Op-Amp"}
    rin = resistors[0] if len(resistors) >= 1 else {"label": "Rin", "value": ""}
    rf = resistors[1] if len(resistors) >= 2 else {"label": "Rf", "value": ""}

    op = d.add(elm.Opamp(sign=True).at((3.0, 0)).label(_comp_label(op_comp), loc="center"))
    in1 = op.absanchors["in1"]
    in2 = op.absanchors["in2"]
    out = op.absanchors["out"]

    # Non-inverting input (+) -> Ground
    d.add(elm.Line().at(in2).left(0.8))
    d.add(elm.Line().down(0.8))
    d.add(elm.Ground())

    # Inverting input (-) -> Rin -> Vin
    d.add(elm.Line().at(in1).left(0.8))
    inv_node = d.here
    d.add(elm.Dot().at(inv_node))
    d.add(elm.Resistor().at(inv_node).left(2.4).label(_comp_label(rin), loc="top"))
    d.add(elm.Dot(open=True).label("Vin", loc="left"))

    # Feedback Rf above opamp from inv_node to out
    d.add(elm.Line().at(inv_node).up(1.6))
    fb_l = d.here
    d.add(elm.Resistor().at(fb_l).right(out[0] - inv_node[0]).label(_comp_label(rf), loc="top"))
    fb_r = d.here
    d.add(elm.Line().at(fb_r).to(out))
    d.add(elm.Dot().at(out))
    d.add(elm.Line().at(out).right(1.0))
    d.add(elm.Dot(open=True).label("Vout", loc="right"))


def _draw_logic_circuit(d: schemdraw.Drawing, comps: list[dict[str, Any]]) -> None:
    gate_map = {
        "and": logic.And,
        "nand": logic.Nand,
        "or": logic.Or,
        "nor": logic.Nor,
        "xor": logic.Xor,
        "xnor": logic.Xnor,
        "not": logic.Not,
    }
    gates = [c for c in comps if c["type"] in gate_map]
    if not gates:
        gates = [{"type": "nand", "label": "G1", "value": ""}]

    x = 0.0
    prev_out = None
    for idx, g in enumerate(gates):
        cls = gate_map[g["type"]]
        gate_el = d.add(cls().at((x, 0)).label(_comp_label(g), loc="top"))
        if g["type"] == "not":
            if prev_out is None:
                d.add(elm.Line().at(gate_el.absanchors["start"]).left(1.0))
                d.add(elm.Dot(open=True).label("A", loc="left"))
            else:
                d.add(elm.Line().at(prev_out).to(gate_el.absanchors["start"]))
        else:
            in1 = gate_el.absanchors["in1"]
            in2 = gate_el.absanchors["in2"]
            if prev_out is None:
                d.add(elm.Line().at(in1).left(1.0))
                d.add(elm.Dot(open=True).label(f"A{idx+1 if idx else ''}", loc="left"))
            else:
                d.add(elm.Line().at(prev_out).to(in1))
            d.add(elm.Line().at(in2).left(1.0))
            d.add(elm.Dot(open=True).label("B" if idx == 0 else f"C{idx}", loc="left"))

        out_pt = gate_el.absanchors["out"]
        if idx == len(gates) - 1:
            d.add(elm.Line().at(out_pt).right(1.0))
            d.add(elm.Dot(open=True).label("Y", loc="right"))
        else:
            d.add(elm.Line().at(out_pt).right(0.8))
            prev_out = d.here
            x = prev_out[0] + 0.3


def _draw_general_grid(d: schemdraw.Drawing, comps: list[dict[str, Any]]) -> None:
    """Clean horizontal-chain schematic fallback placing all listed components with node taps."""
    if not comps:
        d += elm.Line().right().label("Empty circuit")
        return

    spacing_x = 3.2
    row_y = 0.0
    for idx, comp in enumerate(comps):
        x = idx * spacing_x
        ctype = comp["type"]
        lbl = _comp_label(comp)
        if ctype in {"bjt_npn", "bjt_pnp"}:
            cls = elm.BjtNpn if ctype == "bjt_npn" else elm.BjtPnp
            el = d.add(cls(circle=True).at((x + 0.8, row_y)).label(lbl, loc="right"))
            d.add(elm.Line().at(el.absanchors["base"]).left(0.6))
            d.add(elm.Dot(open=True).label("B", loc="left"))
            d.add(elm.Line().at(el.absanchors["collector"]).up(0.6))
            d.add(elm.Dot(open=True).label("C", loc="top"))
            d.add(elm.Line().at(el.absanchors["emitter"]).down(0.6))
            d.add(elm.Ground())
        elif ctype in {"nmos", "pmos"}:
            cls = elm.NFet if ctype == "nmos" else elm.PFet
            el = d.add(cls().at((x + 0.8, row_y)).label(lbl, loc="right"))
            d.add(elm.Line().at(el.absanchors["gate"]).left(0.6))
            d.add(elm.Dot(open=True).label("G", loc="left"))
            d.add(elm.Line().at(el.absanchors["drain"]).up(0.6))
            d.add(elm.Dot(open=True).label("D", loc="top"))
            d.add(elm.Line().at(el.absanchors["source"]).down(0.6))
            d.add(elm.Ground())
        elif ctype == "opamp":
            el = d.add(elm.Opamp(sign=True).at((x + 0.5, row_y)).label(lbl, loc="top"))
            d.add(elm.Dot(open=True).at(el.absanchors["in1"]).label("-", loc="left"))
            d.add(elm.Dot(open=True).at(el.absanchors["in2"]).label("+", loc="left"))
            d.add(elm.Dot(open=True).at(el.absanchors["out"]).label("Out", loc="right"))
        elif ctype in {"and", "nand", "or", "nor", "xor", "xnor", "not"}:
            _draw_logic_circuit(d, [comp])
        else:
            nodes = comp["nodes"]
            n_from = nodes[0] if len(nodes) >= 1 else f"n{idx}"
            n_to = nodes[1] if len(nodes) >= 2 else f"n{idx+1}"
            d.add(_make_two_term(ctype).at((x, row_y)).right(spacing_x).label(lbl, loc="top"))
            if n_from.lower() in GROUND_NAMES:
                d.add(elm.Ground().at((x, row_y)))
            if n_to.lower() in GROUND_NAMES:
                d.add(elm.Ground().at((x + spacing_x, row_y)))


def render_circuit_svg(raw_spec: dict[str, Any]) -> tuple[str | None, list[str], str]:
    """Render structured circuit JSON to crisp SVG + human-readable netlist."""
    spec = normalize_circuit_spec(raw_spec)
    comps = spec["components"]
    if not comps:
        return None, [], spec["title"]

    topo = _detect_topology(spec)
    d = schemdraw.Drawing(canvas="svg", show=False, bgcolor="#ffffff")
    d.config(unit=2.8, fontsize=12, color="#1e293b")

    if topo == "series_loop":
        _draw_series_loop(d, comps)
    elif topo == "voltage_divider":
        _draw_voltage_divider(d, comps)
    elif topo == "common_emitter":
        _draw_common_emitter(d, comps)
    elif topo == "full_wave_rectifier":
        _draw_full_wave_bridge(d, comps)
    elif topo in ("opamp_inverting", "opamp_noninverting"):
        _draw_opamp_inverting(d, comps)
    elif topo == "logic_circuit":
        _draw_logic_circuit(d, comps)
    else:
        _draw_general_grid(d, comps)

    svg_bytes = d.get_imagedata("svg")
    svg_text = svg_bytes.decode("utf-8", errors="replace")
    return svg_text, spec["netlist"], spec["title"]
