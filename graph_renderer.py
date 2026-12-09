"""Deterministic math plotter and truth-table SVG renderer."""

from __future__ import annotations

import ast
import html
import itertools
import math
import operator
import re
from typing import Any

_SAFE_OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.Pow: operator.pow,
    ast.USub: operator.neg,
    ast.UAdd: operator.pos,
}

_SAFE_FUNCS = {
    "sin": math.sin,
    "cos": math.cos,
    "tan": math.tan,
    "exp": math.exp,
    "sqrt": math.sqrt,
    "abs": abs,
    "log": math.log,
    "log10": math.log10,
    "min": min,
    "max": max,
}

_SAFE_CONSTS = {
    "pi": math.pi,
    "e": math.e,
}


def _eval_math_node(node: ast.AST, env: dict[str, float]) -> float:
    if isinstance(node, ast.Expression):
        return _eval_math_node(node.body, env)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return float(node.value)
    if isinstance(node, ast.Name):
        if node.id in env:
            return float(env[node.id])
        if node.id in _SAFE_CONSTS:
            return float(_SAFE_CONSTS[node.id])
        raise ValueError(f"Unknown variable: {node.id}")
    if isinstance(node, ast.BinOp) and type(node.op) in _SAFE_OPS:
        return float(_SAFE_OPS[type(node.op)](_eval_math_node(node.left, env), _eval_math_node(node.right, env)))
    if isinstance(node, ast.UnaryOp) and type(node.op) in _SAFE_OPS:
        return float(_eval_math_node_unary(node, env))
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in _SAFE_FUNCS:
        args = [_eval_math_node(a, env) for a in node.args]
        return float(_SAFE_FUNCS[node.func.id](*args))
    raise ValueError(f"Unsupported math node: {type(node).__name__}")


def _eval_math_node_unary(node: ast.UnaryOp, env: dict[str, float]) -> float:
    return _SAFE_OPS[type(node.op)](_eval_math_node(node.operand, env))


def safe_eval_math(expr: str, env: dict[str, float]) -> float:
    """Safely evaluate simple arithmetic and trig formulas via AST whitelist."""
    cleaned = expr.strip().replace("^", "**")
    tree = ast.parse(cleaned, mode="eval")
    return _eval_math_node(tree, env)


def _eval_bool_tokens(expr: str, row_env: dict[str, int]) -> int:
    """Safely evaluate boolean logic expressions for truth tables."""
    s = expr.strip()
    if "=" in s:
        s = s.split("=", 1)[-1].strip()
    s = re.sub(r"\b([A-Za-z_][A-Za-z0-9_]*)'", r"(not \1)", s)
    s = s.replace("~", " not ").replace("!", " not ")
    s = s.replace("&", " and ").replace("|", " or ").replace("^", " != ")

    # Normalize explicit gate names when written infix/prefix
    upper = s.upper().strip()
    vars_list = sorted(row_env.keys())
    if upper in {"NAND", "AND", "OR", "NOR", "XOR", "XNOR", "NOT"}:
        if upper == "NOT" and vars_list:
            return int(not row_env[vars_list[0]])
        if upper == "AND":
            return int(all(row_env[v] for v in vars_list))
        if upper == "NAND":
            return int(not all(row_env[v] for v in vars_list))
        if upper == "OR":
            return int(any(row_env[v] for v in vars_list))
        if upper == "NOR":
            return int(not any(row_env[v] for v in vars_list))
        if upper == "XOR":
            acc = 0
            for v in vars_list:
                acc ^= row_env[v]
            return acc
        if upper == "XNOR":
            acc = 0
            for v in vars_list:
                acc ^= row_env[v]
            return int(not acc)

    # Support binary gate infix like "A NAND B", "A NOR B", "A XOR B"
    m_infix = re.fullmatch(r"([A-Za-z0-9_]+)\s+(NAND|NOR|XOR|XNOR|AND|OR)\s+([A-Za-z0-9_]+)", s, re.IGNORECASE)
    if m_infix:
        a = int(row_env[m_infix.group(1)])
        b = int(row_env[m_infix.group(3)])
        op = m_infix.group(2).upper()
        return {
            "AND": a & b,
            "NAND": int(not (a & b)),
            "OR": a | b,
            "NOR": int(not (a | b)),
            "XOR": a ^ b,
            "XNOR": int(not (a ^ b)),
        }[op]

    tree = ast.parse(s, mode="eval")

    def _ev(n: ast.AST) -> int:
        if isinstance(n, ast.Expression):
            return _ev(n.body)
        if isinstance(n, ast.Name):
            return int(bool(row_env[n.id]))
        if isinstance(n, ast.Constant) and n.value in (0, 1, True, False):
            return int(bool(n.value))
        if isinstance(n, ast.UnaryOp) and isinstance(n.op, ast.Not):
            return int(not _ev(n.operand))
        if isinstance(n, ast.BoolOp):
            vals = [_ev(v) for v in n.values]
            if isinstance(n.op, ast.And):
                return int(all(vals))
            if isinstance(n.op, ast.Or):
                return int(any(vals))
        if isinstance(n, ast.BinOp):
            lval, rval = _ev(n.left), _ev(n.right)
            if isinstance(n.op, ast.BitAnd):
                return lval & rval
            if isinstance(n.op, ast.BitOr):
                return lval | rval
            if isinstance(n.op, ast.BitXor):
                return lval ^ rval
        if isinstance(n, ast.Compare) and len(n.ops) == 1 and len(n.comparators) == 1:
            lval, rval = _ev(n.left), _ev(n.comparators[0])
            if isinstance(n.ops[0], ast.NotEq):
                return int(lval != rval)
            if isinstance(n.ops[0], ast.Eq):
                return int(lval == rval)
        raise ValueError("Unsupported boolean expression")

    return _ev(tree)


def render_truth_table_svg(raw_spec: dict[str, Any]) -> str | None:
    """Compute boolean truth table rows deterministically and render a clean SVG table."""
    title = str(raw_spec.get("title") or "Truth Table").strip()
    inputs = raw_spec.get("inputs") or ["A", "B"]
    inputs = [str(x).strip() for x in inputs if str(x).strip()][:4]
    if not inputs:
        inputs = ["A", "B"]

    gate = str(raw_spec.get("gate") or "").strip().upper()
    outputs = raw_spec.get("outputs")
    if isinstance(outputs, list) and outputs:
        out_cols = outputs
    else:
        expr = str(raw_spec.get("expression") or gate or "NAND").strip()
        out_name = str(raw_spec.get("output_label") or "Y").strip()
        out_cols = [{"label": out_name, "expression": expr}]

    rows: list[list[int]] = []
    for combo in itertools.product((0, 1), repeat=len(inputs)):
        env = dict(zip(inputs, combo))
        out_vals = []
        for col in out_cols:
            if isinstance(col, dict):
                col_expr = str(col.get("expression") or gate or "NAND")
            else:
                col_expr = str(col)
            try:
                out_vals.append(_eval_bool_tokens(col_expr, env))
            except Exception:
                out_vals.append(0)
        rows.append(list(combo) + out_vals)

    headers = inputs + [
        (str(c.get("label") or "Y") if isinstance(c, dict) else "Y")
        for c in out_cols
    ]

    ncols = len(headers)
    col_w = max(84, min(130, 520 // max(1, ncols)))
    table_w = col_w * ncols
    pad_x = max(40, (620 - table_w) // 2)
    svg_w = max(620, table_w + 80)
    row_h = 34
    head_y = 58
    svg_h = head_y + row_h * (len(rows) + 1) + 28

    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {svg_w} {svg_h}" width="{svg_w}" height="{svg_h}">',
        '<rect width="100%" height="100%" fill="#ffffff" rx="12"/>',
        f'<text x="{svg_w / 2:.1f}" y="34" text-anchor="middle" font-family="system-ui,Segoe UI,sans-serif" font-size="16" font-weight="700" fill="#1e293b">{html.escape(title)}</text>',
        f'<rect x="{pad_x}" y="{head_y}" width="{table_w}" height="{row_h}" fill="#eef2ff" stroke="#6366f1" stroke-width="1.4" rx="6"/>',
    ]

    for c_idx, h in enumerate(headers):
        cx = pad_x + c_idx * col_w + col_w / 2
        is_out = c_idx >= len(inputs)
        color = "#4338ca" if is_out else "#1e293b"
        parts.append(
            f'<text x="{cx:.1f}" y="{head_y + 22}" text-anchor="middle" font-family="system-ui,Segoe UI,sans-serif" font-size="13.5" font-weight="700" fill="{color}">{html.escape(h)}</text>'
        )

    for r_idx, row in enumerate(rows):
        ry = head_y + (r_idx + 1) * row_h
        fill = "#f8fafc" if r_idx % 2 == 1 else "#ffffff"
        parts.append(
            f'<rect x="{pad_x}" y="{ry}" width="{table_w}" height="{row_h}" fill="{fill}" stroke="#cbd5e1" stroke-width="1"/>'
        )
        for c_idx, val in enumerate(row):
            cx = pad_x + c_idx * col_w + col_w / 2
            is_out = c_idx >= len(inputs)
            if is_out:
                fill_txt = "#0284c7" if val == 1 else "#64748b"
                fw = "700"
            else:
                fill_txt = "#1e293b"
                fw = "500"
            parts.append(
                f'<text x="{cx:.1f}" y="{ry + 22}" text-anchor="middle" font-family="ui-monospace,Consolas,monospace" font-size="13.5" font-weight="{fw}" fill="{fill_txt}">{val}</text>'
            )

    for c_idx in range(1, ncols):
        lx = pad_x + c_idx * col_w
        stroke = "#6366f1" if c_idx == len(inputs) else "#cbd5e1"
        sw = "1.6" if c_idx == len(inputs) else "1"
        parts.append(
            f'<line x1="{lx}" y1="{head_y}" x2="{lx}" y2="{head_y + row_h * (len(rows) + 1)}" stroke="{stroke}" stroke-width="{sw}"/>'
        )

    parts.append("</svg>")
    return "\n".join(parts)


def _format_num(val: float) -> str:
    if abs(val) < 1e-9:
        return "0"
    if abs(val) >= 1000 or (0 < abs(val) < 0.01):
        return f"{val:.2g}"
    if abs(val - round(val)) < 1e-6:
        return str(int(round(val)))
    return f"{val:.2f}".rstrip("0").rstrip(".")


def _render_xy_svg(
    title: str,
    x_label: str,
    y_label: str,
    series: list[dict[str, Any]],
    markers: list[dict[str, Any]] | None = None,
    formula_note: str = "",
) -> str:
    W, H = 640, 350
    left, right, top, bottom = 74, 28, 50, 56
    pw = W - left - right
    ph = H - top - bottom

    all_x = [p[0] for s in series for p in s["points"]]
    all_y = [p[1] for s in series for p in s["points"]]
    x_min, x_max = min(all_x), max(all_x)
    y_min, y_max = min(all_y), max(all_y)

    if abs(x_max - x_min) < 1e-9:
        x_max = x_min + 1.0
    if abs(y_max - y_min) < 1e-9:
        y_min -= 1.0
        y_max += 1.0
    else:
        pad_y = (y_max - y_min) * 0.1
        if y_min >= 0 and y_min - pad_y < 0:
            y_min = 0.0
        else:
            y_min -= pad_y
        y_max += pad_y

    def sx(xv: float) -> float:
        return left + ((xv - x_min) / (x_max - x_min)) * pw

    def sy(yv: float) -> float:
        return top + ph - ((yv - y_min) / (y_max - y_min)) * ph

    palette = ["#4f46e5", "#0284c7", "#e11d48", "#059669"]
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" width="{W}" height="{H}">',
        '<rect width="100%" height="100%" fill="#ffffff" rx="12"/>',
        f'<text x="{W / 2:.1f}" y="26" text-anchor="middle" font-family="system-ui,Segoe UI,sans-serif" font-size="15.5" font-weight="700" fill="#1e293b">{html.escape(title)}</text>',
    ]
    if formula_note:
        parts.append(
            f'<text x="{W / 2:.1f}" y="42" text-anchor="middle" font-family="system-ui,Segoe UI,sans-serif" font-size="11.5" fill="#475569">{html.escape(formula_note)}</text>'
        )

    # Grid lines & ticks
    for i in range(5):
        frac = i / 4
        gx = left + frac * pw
        xv = x_min + frac * (x_max - x_min)
        parts.append(f'<line x1="{gx:.1f}" y1="{top}" x2="{gx:.1f}" y2="{top + ph}" stroke="#e2e8f0" stroke-width="1"/>')
        parts.append(
            f'<text x="{gx:.1f}" y="{top + ph + 18}" text-anchor="middle" font-family="system-ui,Segoe UI,sans-serif" font-size="11" fill="#475569">{html.escape(_format_num(xv))}</text>'
        )
        gy = top + ph - frac * ph
        yv = y_min + frac * (y_max - y_min)
        parts.append(f'<line x1="{left}" y1="{gy:.1f}" x2="{left + pw}" y2="{gy:.1f}" stroke="#e2e8f0" stroke-width="1"/>')
        parts.append(
            f'<text x="{left - 8}" y="{gy + 4:.1f}" text-anchor="end" font-family="system-ui,Segoe UI,sans-serif" font-size="11" fill="#475569">{html.escape(_format_num(yv))}</text>'
        )

    # Zero axis highlight if inside range
    if y_min < 0 < y_max:
        zy = sy(0.0)
        parts.append(f'<line x1="{left}" y1="{zy:.1f}" x2="{left + pw}" y2="{zy:.1f}" stroke="#94a3b8" stroke-width="1.2"/>')

    # Frame axes
    parts.append(f'<line x1="{left}" y1="{top}" x2="{left}" y2="{top + ph}" stroke="#334155" stroke-width="1.6"/>')
    parts.append(f'<line x1="{left}" y1="{top + ph}" x2="{left + pw}" y2="{top + ph}" stroke="#334155" stroke-width="1.6"/>')

    # Reference markers
    for m in markers or []:
        mx, my = float(m["x"]), float(m["y"])
        px, py = sx(mx), sy(my)
        parts.append(f'<line x1="{px:.1f}" y1="{top + ph}" x2="{px:.1f}" y2="{py:.1f}" stroke="#0284c7" stroke-width="1.2" stroke-dasharray="4 4"/>')
        parts.append(f'<line x1="{left}" y1="{py:.1f}" x2="{px:.1f}" y2="{py:.1f}" stroke="#0284c7" stroke-width="1.2" stroke-dasharray="4 4"/>')
        parts.append(f'<circle cx="{px:.1f}" cy="{py:.1f}" r="4.2" fill="#e11d48" stroke="#ffffff" stroke-width="1.2"/>')
        lbl = str(m.get("label") or "")
        if lbl:
            anchor = "start" if px < left + pw * 0.65 else "end"
            tx = px + 7 if anchor == "start" else px - 7
            parts.append(
                f'<text x="{tx:.1f}" y="{max(top + 14, py - 6):.1f}" text-anchor="{anchor}" font-family="system-ui,Segoe UI,sans-serif" font-size="11" font-weight="600" fill="#be123c">{html.escape(lbl)}</text>'
            )

    # Plot curves
    for idx, s in enumerate(series):
        color = palette[idx % len(palette)]
        pts = " ".join(f"{sx(x):.1f},{sy(y):.1f}" for x, y in s["points"])
        parts.append(f'<polyline fill="none" stroke="{color}" stroke-width="2.6" stroke-linejoin="round" stroke-linecap="round" points="{pts}"/>')

    # Axis labels
    parts.append(
        f'<text x="{left + pw / 2:.1f}" y="{H - 12}" text-anchor="middle" font-family="system-ui,Segoe UI,sans-serif" font-size="12.5" font-weight="600" fill="#1e293b">{html.escape(x_label)}</text>'
    )
    parts.append(
        f'<text x="18" y="{top + ph / 2:.1f}" text-anchor="middle" transform="rotate(-90 18 {top + ph / 2:.1f})" font-family="system-ui,Segoe UI,sans-serif" font-size="12.5" font-weight="600" fill="#1e293b">{html.escape(y_label)}</text>'
    )
    parts.append("</svg>")
    return "\n".join(parts)


def render_graph_svg(raw_spec: dict[str, Any]) -> str | None:
    """Compute data points from mathematical formulas and render a clean SVG graph."""
    gtype = str(raw_spec.get("graph_type") or raw_spec.get("type") or "custom").strip().lower()
    params = raw_spec.get("params") if isinstance(raw_spec.get("params"), dict) else {}
    n_pts = 240

    if gtype in ("rc_charging", "rc_charge", "rc_discharging", "rc_discharge"):
        v0 = float(params.get("V0") or params.get("V") or 5.0)
        r_val = float(params.get("R") or 1000.0)
        c_val = float(params.get("C") or 1e-6)
        tau = float(params.get("tau") or (r_val * c_val))
        if tau <= 0:
            tau = 1e-3
        # Choose human-readable time unit
        scale, unit = (1e6, "µs") if tau < 1e-3 else ((1e3, "ms") if tau < 1.0 else (1.0, "s"))
        t_max = 5.0 * tau
        charging = "discharg" not in gtype
        pts = []
        for i in range(n_pts + 1):
            t = (i / n_pts) * t_max
            y = v0 * (1.0 - math.exp(-t / tau)) if charging else v0 * math.exp(-t / tau)
            pts.append((t * scale, y))
        tau_val = (0.6321 * v0) if charging else (0.3679 * v0)
        tau_disp = tau * scale
        title = str(raw_spec.get("title") or ("RC Capacitor Charging Curve" if charging else "RC Capacitor Discharging Curve"))
        note = (
            f"Vc(t) = V0(1 - e^(-t/RC))  |  V0={_format_num(v0)} V, tau=RC={_format_num(tau_disp)} {unit}"
            if charging
            else f"Vc(t) = V0*e^(-t/RC)  |  V0={_format_num(v0)} V, tau=RC={_format_num(tau_disp)} {unit}"
        )
        markers = [{"x": tau_disp, "y": tau_val, "label": f"t=tau ({_format_num(tau_val)} V)"}]
        return _render_xy_svg(title, f"Time t ({unit})", "Capacitor Voltage Vc (V)", [{"name": "Vc(t)", "points": pts}], markers, note)

    if gtype == "rlc_resonance":
        r_val = max(0.5, float(params.get("R") or 100.0))
        l_val = max(1e-9, float(params.get("L") or 10e-3))
        c_val = max(1e-12, float(params.get("C") or 1e-6))
        v0 = float(params.get("V") or 10.0)
        f0 = 1.0 / (2.0 * math.pi * math.sqrt(l_val * c_val))
        f_min, f_max = 0.2 * f0, 2.0 * f0
        pts = []
        for i in range(n_pts + 1):
            f = f_min + (i / n_pts) * (f_max - f_min)
            w = 2.0 * math.pi * f
            xl = w * l_val
            xc = 1.0 / (w * c_val)
            z = math.sqrt(r_val * r_val + (xl - xc) ** 2)
            curr_ma = (v0 / z) * 1000.0
            pts.append((f, curr_ma))
        imax_ma = (v0 / r_val) * 1000.0
        title = str(raw_spec.get("title") or "Series RLC Resonance Curve")
        note = f"f0 = 1 / (2*pi*sqrt(LC)) = {_format_num(f0)} Hz, Imax = {_format_num(imax_ma)} mA"
        markers = [{"x": f0, "y": imax_ma, "label": f"f0={_format_num(f0)} Hz"}]
        return _render_xy_svg(title, "Frequency f (Hz)", "Current I (mA)", [{"name": "I(f)", "points": pts}], markers, note)

    if gtype in ("sine", "sine_wave", "half_wave_rectifier", "full_wave_rectifier"):
        vm = float(params.get("Vm") or params.get("V0") or 5.0)
        freq = float(params.get("freq") or 50.0)
        cycles = float(params.get("cycles") or 2.0)
        t_max_ms = (cycles / max(1e-3, freq)) * 1000.0
        pts = []
        for i in range(n_pts + 1):
            t_ms = (i / n_pts) * t_max_ms
            val = vm * math.sin(2.0 * math.pi * freq * (t_ms / 1000.0))
            if gtype == "half_wave_rectifier":
                val = max(0.0, val)
            elif gtype == "full_wave_rectifier":
                val = abs(val)
            pts.append((t_ms, val))
        title = str(raw_spec.get("title") or f"{gtype.replace('_', ' ').title()} Waveform")
        return _render_xy_svg(title, "Time t (ms)", "Voltage V (V)", [{"name": "V(t)", "points": pts}], formula_note=f"Vm={_format_num(vm)} V, f={_format_num(freq)} Hz")

    # Explicit formula expression ("formula": "5 * (1 - exp(-x))")
    formula = str(raw_spec.get("formula") or "").strip()
    if formula:
        x_min = float(raw_spec.get("x_min") if raw_spec.get("x_min") is not None else 0.0)
        x_max = float(raw_spec.get("x_max") if raw_spec.get("x_max") is not None else 10.0)
        if x_max <= x_min:
            x_max = x_min + 10.0
        pts = []
        env_base = {k: float(v) for k, v in params.items() if isinstance(v, (int, float))}
        for i in range(n_pts + 1):
            xv = x_min + (i / n_pts) * (x_max - x_min)
            env = {**env_base, "x": xv, "t": xv, "f": xv, "w": xv}
            try:
                yv = safe_eval_math(formula, env)
                if math.isfinite(yv):
                    pts.append((xv, yv))
            except Exception:
                continue
        if len(pts) >= 2:
            return _render_xy_svg(
                str(raw_spec.get("title") or "Plot"),
                str(raw_spec.get("x_label") or "x"),
                str(raw_spec.get("y_label") or "y"),
                [{"name": formula, "points": pts}],
                formula_note=f"y = {formula}",
            )

    return None
