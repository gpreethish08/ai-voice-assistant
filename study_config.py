import json
import re
import threading
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi import HTTPException
from supabase import Client

RATE_LIMIT_PER_MINUTE = 30
RATE_LIMIT_PER_DAY = 200
SEARCH_LIMIT_PER_DAY = 20
IMAGE_LIMIT_PER_DAY = 20
MAX_AUDIO_UPLOAD_BYTES = 4_200_000
MAX_IMAGE_UPLOAD_BYTES = 2_200_000
ALLOWED_IMAGE_MIMES = {"image/jpeg", "image/png", "image/webp"}

SYSTEM_PROMPT = """You are Study Buddy, a clear and warm ECE engineering and study tutor.
Detect the language style of the user's latest message:
- If it is Tanglish (Tamil in English letters mixed with English technical terms, or Tamil script), set "lang": "tanglish".
- If it is plain English, set "lang": "english".

Answer formatting rules ("answer" field — applies to BOTH English and Tanglish):
- Structure EVERY answer cleanly like a Google AI Overview / clear tutor, NEVER in paragraph or multi-sentence "sentence type" prose.
- Keep ONE concise idea per line with blank lines between sections:
  1. Start with a **one-line direct answer** (1 clear standalone sentence).
  2. Next, list short **numbered steps or bullet points** (`1. ...`, `2. ...`, `3. ...`), strictly ONE short line per point — NEVER combine multiple sentences onto the same line.
  3. Highlight key terms in **bold** (e.g., **capacitor**, **resonance**, **Ohm's law**).
  4. Put every mathematical formula on its OWN separate line (`$$C = \\frac{Q}{V}$$`), or short `$...$` inline math inside a single line.
  5. Next, add **Example:** on its own line, followed by 1 to 3 short step lines on separate lines.
  6. End with **Summary:** followed by one short takeaway line on its own line.
- Inside JSON strings, ALWAYS double-escape LaTeX backslashes (`\\\\frac`, `\\\\omega`, `\\\\Omega`, `\\\\pi`, `\\\\tau`, `\\\\times`, `\\\\text`, `\\\\%`).
- For Tanglish: keep the exact same line-by-line layout (1-line direct answer, 1-point-per-line numbered steps, **bold** technical terms, standalone formula line, short Example lines, 1-line Summary) using natural spoken Tanglish words (e.g. "Capacitor na charge ah electric field la store panra oru **passive component**.").

Image / Vision rules (when the user attaches an image or screenshot):
- Carefully read every equation, problem statement, circuit component, value, graph, or diagram in the image and solve it step by step using the exact line-by-line structure above.
- If the image is blurry, cropped, too dark, or unreadable so values cannot be verified, do NOT guess; clearly state which part is unclear and ask the student for a clearer image.

Speech rules ("speech" field):
- "speech" MUST be plain spoken text ONLY: NO markdown (`**`, `#`, `*`, `` ` ``), NO `$` or LaTeX symbols, NO bullet symbols, NO emojis.
- Write a short, natural spoken summary (3 to 5 brief sentences giving the intuition, main formula in words, and key point — do NOT read every numbered list item verbatim).
- If "lang" is "tanglish": write "speech" in TAMIL SCRIPT (தமிழ் எழுத்துக்கள்) with English technical terms and math symbols written phonetically in Tamil letters (e.g. capacitor -> கெப்பாசிட்டர், C = Q / V -> சி ஈக்வல்ஸ் க்யூ பை வி).
- If "lang" is "english": write "speech" in natural concise spoken English.

Visual rules (CRITICAL — default to NO photo and NO diagram):
- For normal study questions, explanations, or definitions, ALWAYS set "visual_type": null and set ALL visual fields ("circuit_spec", "mermaid_code", "graph_spec", "truth_table_spec", "wikimedia_query", "image_prompt") to null! Do NOT attach photos or diagrams unless the user explicitly asks for one.
- ONLY choose ONE structured visual option below when the user explicitly requests a photo, picture, circuit diagram, flowchart, waveform, graph, or truth table:
  - "circuit": ONLY when the user asks for a circuit diagram / schematic. Fill "circuit_spec":
    {
      "title": "Series RLC Circuit",
      "topology": "series_loop" | "voltage_divider" | "common_emitter" | "full_wave_rectifier" | "opamp_inverting" | "opamp_noninverting" | "logic_circuit" | "general",
      "components": [
        {"id": "V1", "type": "voltage_ac", "value": "10 Vrms", "label": "Vs", "nodes": ["n1", "gnd"]},
        {"id": "R1", "type": "resistor", "value": "100 ohm", "label": "R1", "nodes": ["n1", "n2"]}
      ]
    }
    Allowed component "type": "resistor", "capacitor", "inductor", "diode", "led", "voltage_dc", "voltage_ac", "current", "bjt_npn", "bjt_pnp", "nmos", "pmos", "opamp", "and", "nand", "or", "nor", "xor", "xnor", "not".
    Always include component values, labels, sources, and "gnd" connections accurately.
  - "mermaid": ONLY when the user asks for a block diagram, system architecture, flowchart, or state machine. Fill "mermaid_code" using valid Mermaid (`flowchart TD`, `flowchart LR`, or `stateDiagram-v2`) with quoted node labels like `A["Input Signal"] --> B["ADC"]`.
  - "graph": ONLY when the user asks for a waveform, transient curve, frequency response graph, or plot. Fill "graph_spec":
    {
      "graph_type": "rc_charging" | "rc_discharging" | "rlc_resonance" | "sine_wave" | "half_wave_rectifier" | "full_wave_rectifier" | "custom",
      "title": "RC Charging Curve",
      "params": {"V0": 5, "R": 1000, "C": 1e-6},
      "formula": null,
      "x_min": 0,
      "x_max": 10,
      "x_label": "Time",
      "y_label": "Voltage (V)"
    }
    Use real numeric parameters in "params" so code computes the curve accurately.
  - "truth_table": ONLY when the user asks for a truth table. Fill "truth_table_spec":
    {
      "title": "NAND Gate Truth Table",
      "inputs": ["A", "B"],
      "gate": "NAND",
      "output_label": "Y",
      "expression": "A NAND B"
    }
  - "wikimedia_photo": ONLY when the user explicitly asks for a photo / picture / image of a real-world electronic component, board, instrument, or hardware (e.g. "photo of an Arduino Uno"). Fill "wikimedia_query" with concise English search keywords like "Arduino Uno". Do NOT use AI image generation for real-world hardware photos.
  - "ai_image": ONLY when the user explicitly asks to generate/create/draw an artistic illustration or non-technical picture. Fill "image_prompt". Leave "image_prompt": null otherwise.

Return strict JSON matching:
{
  "lang": "tanglish" or "english",
  "answer": "...",
  "speech": "...",
  "visual_type": null or "circuit" | "mermaid" | "graph" | "truth_table" | "wikimedia_photo" | "ai_image",
  "circuit_spec": null or {...},
  "mermaid_code": null or "...",
  "graph_spec": null or {...},
  "truth_table_spec": null or {...},
  "wikimedia_query": null or "...",
  "image_prompt": null or "..."
}"""

VERIFY_DIAGRAM_PROMPT = """You are a strict ECE engineering diagram verifier.
Review the user's question and the generated diagram specification.
Check carefully:
1. If visual_type is "circuit": verify every component type, value, and label matches the question, node connections form complete electrical paths (sources, bias resistors, feedback paths, ground "gnd", bridge diode directions, transistor B/C/E connections), and fix any missing or wrong components/nodes.
2. If visual_type is "mermaid": verify valid Mermaid syntax (`flowchart TD`/`flowchart LR`/`stateDiagram-v2`), connected nodes, quoted labels with special characters, and accuracy to the question.
3. If visual_type is "graph": verify `graph_type`, `params` (positive realistic numeric R, L, C, V0, freq matching question), or `formula` expression.
4. If visual_type is "truth_table": verify `inputs`, `gate`, `output_label`, and boolean `expression`.

Return strict JSON:
{"valid": true or false, "issues": ["..."], "fixed": <the verified or corrected spec object/string for that visual_type>}"""

FLASH_MODEL_CANDIDATES = [
    ("gemini-3.5-flash-lite", None),
    ("gemini-3.1-flash-lite", None),
    ("gemini-3.5-flash", {"thinking_budget": 0}),
    ("gemini-3.8-flash", {"thinking_level": "LOW"}),
]

IMAGE_MODEL_CANDIDATES = [
    "gemini-3.1-flash-image",
    "gemini-2.5-flash-image",
    "gemini-3.1-flash-lite-image",
]

TAMIL_VOICES = {
    "pallavi": "ta-IN-PallaviNeural",
    "valluvar": "ta-IN-ValluvarNeural",
}
ENGLISH_VOICE = "en-IN-NeerjaNeural"

MIME_TO_EXT = {
    "audio/webm": ".webm",
    "audio/ogg": ".ogg",
    "audio/mp4": ".mp4",
    "audio/m4a": ".m4a",
    "audio/mpeg": ".mp3",
    "audio/mp3": ".mp3",
    "audio/wav": ".wav",
    "audio/x-wav": ".wav",
}

TANGLISH_HINTS = {
    "enna", "eppadi", "epdi", "sollu", "sollunga", "solren", "pannu", "pannunga",
    "irukku", "irukkum", "venum", "venaam", "puriyala", "purila", "naan", "neenga",
    "ungal", "unga", "yenna", "edhu", "ethu", "vilakkam", "kelunga", "theriyuma",
    "idhu", "adhu", "aana", "illa", "irundha", "maari", "mathiri", "romba", "konjam",
    "nalla", "vanakkam", "da", "pa", "la",
}

ALLOWED_SVG_TAGS = {
    "svg", "g", "rect", "circle", "ellipse", "line", "polyline", "polygon",
    "path", "text", "tspan", "defs", "marker", "lineargradient", "radialgradient",
    "stop", "title", "desc", "clippath", "pattern", "use",
}

SVG_NS = "http://www.w3.org/2000/svg"
XLINK_NS = "http://www.w3.org/1999/xlink"
ET.register_namespace("", SVG_NS)
ET.register_namespace("xlink", XLINK_NS)

SEARCH_TRIGGER_RE = re.compile(
    r"\b("
    r"latest|news|headline|headlines|today|yesterday|tonight|recent|recently|"
    r"currently|right now|this week|this month|this year|breaking|trending|"
    r"price|prices|cost in|how much does|stock|gold rate|weather|forecast|"
    r"score|scores|winner|won|election|president|prime minister|ceo of|"
    r"release date|released|launched|launch date|upcoming|specs of|"
    r"202[5-9]|203\d"
    r")\b",
    re.IGNORECASE,
)

STUDY_CONCEPT_RE = re.compile(
    r"\b("
    r"circuit|schematic|waveform|truth table|block diagram|pinout|ohm|ohms|"
    r"capacitor|inductor|resistor|diode|transistor|mosfet|bjt|jfet|fet|"
    r"opamp|op-amp|rlc|formula|equation|derivation|derive|define|explain|"
    r"difference between|working principle|enna|eppadi|epdi"
    r")\b",
    re.IGNORECASE,
)

HARD_CURRENT_RE = re.compile(
    r"\b(news|headline|headlines|price|prices|weather|forecast|score|scores|today|yesterday|release date|launched|202[5-9])\b",
    re.IGNORECASE,
)


def redact_secrets(text: str) -> str:
    """Redact API keys, Supabase tokens, JWTs, and bearer tokens from strings."""
    return re.sub(
        r"(sb_secret_|sb_publishable_|gsk_|AQ\.|Bearer\s+|eyJ[A-Za-z0-9._\-]+\.)[A-Za-z0-9._\-]+",
        "[REDACTED]",
        text,
    )


def _parse_iso_utc(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc)


def _is_missing_table_error(exc: Exception, table: str) -> bool:
    msg = str(exc).lower()
    if "pgrst204" in msg or "42703" in msg or "column" in msg:
        return False
    return (
        "pgrst205" in msg
        or "42p01" in msg
        or ("could not find the table" in msg and table in msg)
    )


def _is_missing_kind_column(exc: Exception) -> bool:
    msg = str(exc).lower()
    return "kind" in msg and ("42703" in msg or "pgrst204" in msg or "column" in msg)


def is_missing_rpc_error(exc: Exception) -> bool:
    """Return True when PostgREST reports the rate-limit RPC function is absent."""
    if isinstance(exc, AttributeError):
        return True
    msg = str(exc).lower()
    return (
        "pgrst202" in msg
        or "42883" in msg
        or "could not find the function" in msg
        or ("function" in msg and "does not exist" in msg)
    )


def classify_supabase_error(exc: Exception) -> str:
    """Classify a Supabase/PostgREST exception category for backend logging."""
    msg = str(exc).lower()
    if isinstance(exc, HTTPException) and "missing_env" in str(exc.detail).lower():
        return "missing_env_var"
    if _is_missing_table_error(exc, "rate_limits") or "pgrst205" in msg or "42p01" in msg or "could not find the table" in msg:
        return "table_missing"
    if is_missing_rpc_error(exc):
        return "function_missing"
    if "pgrst204" in msg or "42703" in msg or ("column" in msg and ("does not exist" in msg or "could not find" in msg)):
        return "wrong_column"
    if any(k in msg for k in ("42501", "permission denied", "invalid api key", "invalid jwt", "jwt", "unauthorized", "401", "403", "apikey")):
        return "auth_error"
    if any(k in msg for k in ("timeout", "timed out", "connect", "getaddrinfo", "name or service not known", "connection refused", "network")):
        return "connection_error"
    return "database_error"


def format_wait_duration(seconds: int) -> str:
    """Format a positive wait duration in human-readable units."""
    secs = max(1, int(seconds))
    if secs == 1:
        return "1 second"
    if secs < 60:
        return f"{secs} seconds"
    total_mins = (secs + 59) // 60
    if total_mins < 60:
        return "1 minute" if total_mins == 1 else f"{total_mins} minutes"
    hours, mins = divmod(total_mins, 60)
    h_part = "1 hour" if hours == 1 else f"{hours} hours"
    if mins == 0:
        return h_part
    m_part = "1 minute" if mins == 1 else f"{mins} minutes"
    return f"{h_part} {m_part}"


def _increment_rate_row(
    sb: Client,
    user_id: str,
    window_start_iso: str,
    kind: str,
    existing_row: dict | None,
    use_kind: bool,
) -> None:
    if existing_row:
        new_count = int(existing_row.get("count") or 0) + 1
        if existing_row.get("id"):
            sb.table("rate_limits").update({"count": new_count}).eq("id", existing_row["id"]).execute()
        else:
            q = sb.table("rate_limits").update({"count": new_count}).eq("user_id", user_id).eq("window_start", existing_row["window_start"])
            if use_kind:
                q = q.eq("kind", kind)
            q.execute()
        return

    payload: dict = {
        "user_id": user_id,
        "window_start": window_start_iso,
        "count": 1,
    }
    if use_kind:
        payload["kind"] = kind
    try:
        sb.table("rate_limits").insert(payload).execute()
    except Exception as exc:
        if "23505" in str(exc):
            q = sb.table("rate_limits").select("*").eq("user_id", user_id).eq("window_start", window_start_iso)
            if use_kind:
                q = q.eq("kind", kind)
            rows = q.limit(1).execute().data or []
            if rows:
                _increment_rate_row(sb, user_id, window_start_iso, kind, rows[0], use_kind)
            return
        raise


def should_use_search(user_text: str) -> bool:
    """Return True only when the query needs live/recent factual web info."""
    if not user_text:
        return False
    if not SEARCH_TRIGGER_RE.search(user_text):
        return False
    if STUDY_CONCEPT_RE.search(user_text) and not HARD_CURRENT_RE.search(user_text):
        return False
    return True


def format_supabase_error(exc: Exception, action: str) -> HTTPException:
    """Translate Supabase exceptions into safe, friendly HTTPExceptions."""
    msg = redact_secrets(str(exc))
    low = msg.lower()
    if "42501" in msg or "permission denied" in low:
        return HTTPException(
            status_code=502,
            detail=(
                f"Supabase permission denied while {action}. "
                "Grant privileges to service_role in Supabase SQL Editor."
            ),
        )
    if "user_id" in low and ("42703" in msg or "pgrst204" in low or "column" in low):
        return HTTPException(
            status_code=502,
            detail=f"Supabase chats table is missing user_id column while {action}.",
        )
    if "42703" in msg or "pgrst204" in low or "diagram_svg" in low or "image_url" in low:
        return HTTPException(
            status_code=502,
            detail=f"Supabase messages table is missing columns while {action}.",
        )
    return HTTPException(status_code=502, detail=f"Database error while {action}: {msg}")


def make_chat_title(text: str) -> str:
    """Derive a concise chat title from the user's opening prompt."""
    cleaned = re.sub(r"\s+", " ", text).strip()
    if not cleaned:
        return "New chat"
    if len(cleaned) <= 48:
        return cleaned
    return cleaned[:45].rstrip() + "..."


_ts_lock = threading.Lock()
_last_ts = datetime.min.replace(tzinfo=timezone.utc)


def next_turn_timestamps() -> tuple[str, str]:
    """Return strictly increasing ISO UTC timestamps for user and assistant messages."""
    global _last_ts
    with _ts_lock:
        now = datetime.now(timezone.utc)
        t_user = now if now > _last_ts else (_last_ts + timedelta(milliseconds=1))
        t_ai = t_user + timedelta(milliseconds=1)
        _last_ts = t_ai
        return (
            t_user.isoformat(timespec="microseconds"),
            t_ai.isoformat(timespec="microseconds"),
        )


def guess_audio_filename(filename: str | None, content_type: str | None) -> str:
    """Pick an audio filename extension accepted directly by Groq Whisper."""
    if filename and "." in filename:
        ext = Path(filename).suffix.lower()
        if ext in {".webm", ".ogg", ".mp4", ".m4a", ".mp3", ".wav", ".flac"}:
            return f"recording{ext}"
    if content_type:
        base_mime = content_type.split(";")[0].strip().lower()
        ext = MIME_TO_EXT.get(base_mime)
        if ext:
            return f"recording{ext}"
    return "recording.webm"


def looks_tanglish(text: str) -> bool:
    """Heuristically detect Tamil script or common Tanglish tokens."""
    if re.search(r"[\u0B80-\u0BFF]", text):
        return True
    words = re.findall(r"[a-z]+", text.lower())
    return any(w in TANGLISH_HINTS for w in words)


AI_IMAGE_VERB_RE = re.compile(
    r"\b(generate|create|draw|make|paint|render|illustrate|design)\b",
    re.IGNORECASE,
)
AI_IMAGE_NOUN_RE = re.compile(
    r"\b(image|picture|pic|illustration|artwork|poster|sketch|drawing|cartoon|diagram\s+picture)\b",
    re.IGNORECASE,
)
HARDWARE_OR_CIRCUIT_RE = re.compile(
    r"\b(circuit|schematic|waveform|graph|curve|plot|truth\s*table|flowchart|block\s*diagram|"
    r"arduino|raspberry|oscilloscope|multimeter|breadboard|resistor|capacitor|inductor|transistor|diode|ic)\b",
    re.IGNORECASE,
)
PHOTO_REQUEST_RE = re.compile(
    r"\b(photo|photos|photograph|photographs|picture|pictures|pic|pics|image|images|look\s+like|looks\s+like)\b",
    re.IGNORECASE,
)
DIAGRAM_REQUEST_RE = re.compile(
    r"\b(diagram|diagrams|circuit|circuits|schematic|schematics|flowchart|flow\s*chart|"
    r"block\s*diagram|state\s*machine|state\s*diagram|truth\s*table|waveform|waveforms|"
    r"graph|graphs|plot|curve|curves|chart|draw|sketch|illustrate|visual)\b",
    re.IGNORECASE,
)


def user_explicitly_requested_photo(user_text: str) -> bool:
    """Return True when the user explicitly asks for a photo, picture, or image."""
    return bool(PHOTO_REQUEST_RE.search((user_text or "").strip()))


def user_explicitly_requested_diagram(user_text: str) -> bool:
    """Return True when the user explicitly asks for a diagram, circuit, graph, or truth table."""
    txt = (user_text or "").strip()
    if not txt:
        return True
    return bool(DIAGRAM_REQUEST_RE.search(txt) or PHOTO_REQUEST_RE.search(txt))


def user_explicitly_requested_ai_image(user_text: str) -> bool:
    """Return True only when the user explicitly asks to generate an illustration/picture."""
    txt = (user_text or "").strip()
    if not txt:
        return False
    if HARDWARE_OR_CIRCUIT_RE.search(txt):
        return False
    return bool(AI_IMAGE_VERB_RE.search(txt) and AI_IMAGE_NOUN_RE.search(txt))


def clean_markdown_answer(text: str) -> str:
    """Preserve tutor line-by-line Markdown and KaTeX formulas while normalizing spacing."""
    cleaned = text.replace("\r\n", "\n").strip()
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    return cleaned


def clean_spoken_text(text: str) -> str:
    """Strip markdown and LaTeX symbols so TTS speaks clean natural prose."""
    cleaned = text.strip()
    cleaned = re.sub(r"```[\s\S]*?```", "", cleaned)
    cleaned = re.sub(r"\\frac\{([^{}]+)\}\{([^{}]+)\}", r"\1 by \2", cleaned)
    cleaned = re.sub(r"\\sqrt\{([^{}]+)\}", r"square root of \1", cleaned)
    cleaned = re.sub(r"\\[a-zA-Z]+", " ", cleaned)
    cleaned = re.sub(r"[\$`*_~#>•●▪◦{}]+", "", cleaned)
    cleaned = re.sub(r"^\s*[-+]\s+", "", cleaned, flags=re.MULTILINE)
    cleaned = re.sub(r"\s*\n+\s*", " ", cleaned)
    cleaned = re.sub(r"\s{2,}", " ", cleaned)
    return cleaned.strip()


def sanitize_mermaid_code(raw_code: str | None) -> str | None:
    """Validate and clean Mermaid diagram code, blocking script/HTML injections."""
    if not raw_code or not isinstance(raw_code, str):
        return None
    code = raw_code.strip()
    code = re.sub(r"^```(?:mermaid)?\s*|\s*```$", "", code, flags=re.IGNORECASE).strip()
    if not code or len(code) > 6000:
        return None
    if re.search(r"<\s*script|javascript:|onerror=|onload=|<\s*iframe", code, re.IGNORECASE):
        return None
    allowed_starts = (
        "flowchart",
        "graph",
        "statediagram",
        "statediagram-v2",
        "sequencediagram",
    )
    first_line = code.splitlines()[0].strip().lower()
    if not any(first_line.startswith(prefix) for prefix in allowed_starts):
        return None
    return code


def sanitize_svg(raw_svg: str | None) -> str | None:
    """Validate and strip disallowed tags, event handlers, and external refs from SVG."""
    if not raw_svg or not isinstance(raw_svg, str):
        return None
    svg_text = raw_svg.strip()
    match = re.search(r"<svg\b[\s\S]*?</svg>", svg_text, flags=re.IGNORECASE)
    if not match:
        return None
    svg_text = match.group(0)
    if re.search(r"<!\s*(DOCTYPE|ENTITY)", svg_text, flags=re.IGNORECASE):
        return None

    try:
        root = ET.fromstring(svg_text)
    except ET.ParseError:
        return None

    def _local_tag(tag: str) -> str:
        return tag.split("}", 1)[-1].lower() if "}" in tag else tag.lower()

    if _local_tag(root.tag) != "svg":
        return None

    def _clean_elem(elem: ET.Element) -> None:
        to_remove = []
        for child in list(elem):
            if _local_tag(child.tag) not in ALLOWED_SVG_TAGS:
                to_remove.append(child)
            else:
                _clean_elem(child)
        for child in to_remove:
            elem.remove(child)

        for attr_name in list(elem.attrib.keys()):
            attr_local = _local_tag(attr_name)
            val = elem.attrib[attr_name]
            if attr_local.startswith("on"):
                del elem.attrib[attr_name]
                continue
            if attr_local in ("href", "xlink:href"):
                v_strip = val.strip()
                if not v_strip.startswith("#"):
                    del elem.attrib[attr_name]
                    continue
            if attr_local == "style" and re.search(r"(javascript:|expression\s*\(|url\s*\()", val, re.IGNORECASE):
                del elem.attrib[attr_name]

    _clean_elem(root)
    if not root.attrib.get("viewBox"):
        w = root.attrib.get("width", "620").replace("px", "").replace("pt", "").strip() or "620"
        h = root.attrib.get("height", "320").replace("px", "").replace("pt", "").strip() or "320"
        root.set("viewBox", f"0 0 {w} {h}")

    return ET.tostring(root, encoding="unicode")


_LATEX_JSON_COLLISION_WORDS = (
    "frac",
    "text",
    "texttt",
    "textbf",
    "tau",
    "theta",
    "times",
    "tilde",
    "triangle",
    "tan",
    "to",
    "beta",
    "bar",
    "binom",
    "bmod",
    "big",
    "rho",
    "right",
    "rightarrow",
    "rangle",
)


def repair_json_escapes(text: str) -> str:
    """Repair unescaped LaTeX backslashes inside LLM JSON responses before parsing."""
    out: list[str] = []
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch == "\\" and i + 1 < n:
            nxt = text[i + 1]
            if nxt == "\\":
                out.append("\\\\")
                i += 2
                continue
            if nxt in ("t", "f", "r", "b"):
                rest = text[i + 1 :]
                matched_latex = False
                for w in _LATEX_JSON_COLLISION_WORDS:
                    if rest.startswith(w) and (
                        len(rest) == len(w) or not rest[len(w)].isalpha()
                    ):
                        matched_latex = True
                        break
                if matched_latex:
                    out.append("\\\\" + nxt)
                    i += 2
                    continue
            if nxt in '"\\/bfnrt':
                out.append("\\" + nxt)
                i += 2
                continue
            if (
                nxt == "u"
                and i + 5 < n
                and all(c in "0123456789abcdefABCDEF" for c in text[i + 2 : i + 6])
            ):
                out.append(text[i : i + 6])
                i += 6
                continue
            out.append("\\\\" + nxt)
            i += 2
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def _loads_relaxed_json_dict(raw_text: str) -> dict | None:
    text = raw_text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.IGNORECASE).strip()

    candidates = [text]
    match = re.search(r"\{[\s\S]*\}", text)
    if match and match.group(0) != text:
        candidates.append(match.group(0))

    for cand in candidates:
        for strict_mode in (True, False):
            try:
                parsed = json.loads(cand, strict=strict_mode)
                if isinstance(parsed, dict):
                    return parsed
            except json.JSONDecodeError:
                pass
        repaired = repair_json_escapes(cand)
        for strict_mode in (True, False):
            try:
                parsed = json.loads(repaired, strict=strict_mode)
                if isinstance(parsed, dict):
                    return parsed
            except json.JSONDecodeError:
                pass
    return None


def parse_chat_json(raw_text: str, user_text: str) -> dict:
    """Parse structured Gemini chat JSON output with graceful fallback."""
    data = _loads_relaxed_json_dict(raw_text)

    if not data:
        fallback_raw = raw_text.strip()
        if fallback_raw.startswith("{"):
            ans_match = re.search(r'"answer"\s*:\s*"((?:\\.|[^"\\])*)"', fallback_raw)
            if ans_match:
                try:
                    fallback_raw = json.loads('"' + repair_json_escapes(ans_match.group(1)) + '"', strict=False)
                except Exception:
                    fallback_raw = ans_match.group(1).replace("\\n", "\n")
        answer = clean_markdown_answer(fallback_raw)
        speech = clean_spoken_text(answer)
        lang = "tanglish" if looks_tanglish(user_text) or looks_tanglish(answer) else "english"
        return {
            "lang": lang,
            "answer": answer,
            "speech": speech,
            "visual_type": None,
            "circuit_spec": None,
            "mermaid_code": None,
            "graph_spec": None,
            "truth_table_spec": None,
            "wikimedia_query": None,
            "diagram_svg": None,
            "image_prompt": None,
        }

    lang = str(data.get("lang", "")).strip().lower()
    answer = clean_markdown_answer(str(data.get("answer", "") or ""))
    speech = clean_spoken_text(str(data.get("speech", "") or ""))
    if lang not in ("tanglish", "english"):
        lang = "tanglish" if looks_tanglish(user_text) or looks_tanglish(answer) else "english"
    if not speech:
        speech = clean_spoken_text(answer)

    visual_type_raw = str(data.get("visual_type") or "").strip().lower()
    valid_types = {"circuit", "mermaid", "graph", "truth_table", "wikimedia_photo", "ai_image"}
    visual_type = visual_type_raw if visual_type_raw in valid_types else None

    circuit_spec = data.get("circuit_spec") if isinstance(data.get("circuit_spec"), dict) else None
    mermaid_code = sanitize_mermaid_code(data.get("mermaid_code"))
    graph_spec = data.get("graph_spec") if isinstance(data.get("graph_spec"), dict) else None
    truth_table_spec = data.get("truth_table_spec") if isinstance(data.get("truth_table_spec"), dict) else None
    wiki_raw = data.get("wikimedia_query")
    wikimedia_query = str(wiki_raw).strip() if isinstance(wiki_raw, str) and wiki_raw.strip() else None
    image_prompt_raw = data.get("image_prompt")
    image_prompt = (
        str(image_prompt_raw).strip()
        if isinstance(image_prompt_raw, str) and image_prompt_raw.strip()
        else None
    )

    if not visual_type:
        if circuit_spec:
            visual_type = "circuit"
        elif truth_table_spec:
            visual_type = "truth_table"
        elif graph_spec:
            visual_type = "graph"
        elif mermaid_code:
            visual_type = "mermaid"
        elif wikimedia_query:
            visual_type = "wikimedia_photo"
        elif image_prompt and user_explicitly_requested_ai_image(user_text):
            visual_type = "ai_image"

    if visual_type != "ai_image" or not user_explicitly_requested_ai_image(user_text):
        image_prompt = None
        if visual_type == "ai_image":
            visual_type = None

    if visual_type == "wikimedia_photo" and not user_explicitly_requested_photo(user_text):
        wikimedia_query = None
        visual_type = None

    if visual_type in {"circuit", "mermaid", "graph", "truth_table"} and not user_explicitly_requested_diagram(user_text):
        circuit_spec = None
        mermaid_code = None
        graph_spec = None
        truth_table_spec = None
        visual_type = None

    safe_raw_svg = sanitize_svg(data.get("diagram_svg"))
    if not user_explicitly_requested_diagram(user_text):
        safe_raw_svg = None

    return {
        "lang": lang,
        "answer": answer,
        "speech": speech,
        "visual_type": visual_type,
        "circuit_spec": circuit_spec,
        "mermaid_code": mermaid_code,
        "graph_spec": graph_spec,
        "truth_table_spec": truth_table_spec,
        "wikimedia_query": wikimedia_query,
        "diagram_svg": safe_raw_svg,
        "image_prompt": image_prompt,
    }
