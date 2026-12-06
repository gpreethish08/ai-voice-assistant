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
MAX_AUDIO_UPLOAD_BYTES = 4_200_000

SYSTEM_PROMPT = """You are Study Buddy, a friendly study buddy for an ECE engineering student (you also answer general doubts).
Detect the language style of the user's latest message:
- If it is Tanglish (Tamil in English letters mixed with English technical terms, or Tamil script), set "lang": "tanglish".
- If it is plain English, set "lang": "english".

Answer style rules:
- For Tanglish: Talk like a friendly senior explaining to a junior over tea. Natural spoken Tanglish, short sentences, simple everyday words, English only for technical terms. Start with the simple idea, then one real-life example, then the formula or key point. Do not translate word by word and do not sound like a textbook. Example style: "Capacitor na simple ah sonna oru chinna battery maari. Charge ah store pannum, apram thevai pada bodhu vittudum. Formula C = Q / V."
- For English: Keep answers short, warm, clear, and spoken-style. Explain step by step in simple words with an intuitive example and key formula when relevant.
- In both "answer" and "speech": NO markdown, NO asterisks, NO bullet symbols, NO emojis.

Speech field rules:
- If "lang" is "tanglish": write "speech" as the exact same explanation in TAMIL SCRIPT (தமிழ் எழுத்துக்கள்), with ALL English technical words also written phonetically in Tamil letters (example: capacitor -> கெப்பாசிட்டர், resistor -> ரெசிஸ்டர், voltage -> வோல்டேஜ், current -> கரண்ட், formula -> ஃபார்முலா, diode -> டயோட், series RLC circuit -> சீரிஸ் ஆர் எல் சி சர்க்யூட்), so a Tamil text-to-speech voice pronounces every word naturally. Read math symbols clearly in Tamil words too (example: C = Q / V -> சி ஈக்வல்ஸ் க்யூ பை வி).
- If "lang" is "english": set "speech" equal to "answer".

Visuals rules:
- "diagram_svg": Whenever the question is about a circuit, schematic, waveform, graph, block diagram, truth table, pinout, or any visual diagram that helps, provide a clean, valid, well-labelled inline <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 620 320">...</svg>. Use a white/light background (<rect width="100%" height="100%" fill="#ffffff" rx="12"/>), crisp dark strokes (#1e293b) and clean accent colors (#6366f1, #0284c7, #e11d48), proper engineering component symbols (zig-zag resistors, loops for inductors, parallel plates for capacitors, source circles, ground, axes/curves, logic gates, blocks), clear non-overlapping labels and values, and NO scripts. Otherwise null.
- "image_prompt": Only when a real-looking photo or concept illustration helps (and NOT for circuits, waveforms, graphs, block diagrams, or truth tables — always prefer diagram_svg for those!), write a concise descriptive prompt for image generation. Otherwise null. Never set image_prompt for a circuit.

Return strict JSON:
{"lang": "tanglish" or "english", "answer": "...", "speech": "...", "diagram_svg": null or "...", "image_prompt": null or "..."}"""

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


def clean_spoken_text(text: str) -> str:
    """Strip markdown syntax and excess whitespace from prose and speech text."""
    cleaned = text.strip()
    cleaned = re.sub(r"```[\s\S]*?```", "", cleaned)
    cleaned = re.sub(r"[`*_~#>•●▪◦]+", "", cleaned)
    cleaned = re.sub(r"^\s*[-+]\s+", "", cleaned, flags=re.MULTILINE)
    cleaned = re.sub(r"\s*\n+\s*", " ", cleaned)
    cleaned = re.sub(r"\s{2,}", " ", cleaned)
    return cleaned.strip()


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
        w = root.attrib.get("width", "620").replace("px", "").strip() or "620"
        h = root.attrib.get("height", "320").replace("px", "").strip() or "320"
        root.set("viewBox", f"0 0 {w} {h}")

    return ET.tostring(root, encoding="unicode")


def parse_chat_json(raw_text: str, user_text: str) -> dict:
    """Parse structured Gemini chat JSON output with graceful fallback."""
    text = raw_text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.IGNORECASE).strip()

    data = None
    try:
        parsed = json.loads(text)
        if isinstance(parsed, dict):
            data = parsed
    except json.JSONDecodeError:
        match = re.search(r"\{[\s\S]*\}", text)
        if match:
            try:
                parsed = json.loads(match.group(0))
                if isinstance(parsed, dict):
                    data = parsed
            except json.JSONDecodeError:
                pass

    if not data:
        answer = clean_spoken_text(text)
        lang = "tanglish" if looks_tanglish(user_text) or looks_tanglish(answer) else "english"
        return {
            "lang": lang,
            "answer": answer,
            "speech": answer,
            "diagram_svg": None,
            "image_prompt": None,
        }

    lang = str(data.get("lang", "")).strip().lower()
    answer = clean_spoken_text(str(data.get("answer", "") or ""))
    speech = clean_spoken_text(str(data.get("speech", "") or ""))
    if lang not in ("tanglish", "english"):
        lang = "tanglish" if looks_tanglish(user_text) or looks_tanglish(answer) else "english"
    if not speech:
        speech = answer
    if lang == "english":
        speech = answer

    diagram_svg = sanitize_svg(data.get("diagram_svg"))
    image_prompt_raw = data.get("image_prompt")
    image_prompt = (
        str(image_prompt_raw).strip()
        if isinstance(image_prompt_raw, str) and image_prompt_raw.strip()
        else None
    )
    if diagram_svg:
        image_prompt = None

    return {
        "lang": lang,
        "answer": answer,
        "speech": speech,
        "diagram_svg": diagram_svg,
        "image_prompt": image_prompt,
    }
