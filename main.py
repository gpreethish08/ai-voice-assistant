import asyncio
import base64
import functools
import io
import json
import logging
import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Literal
import urllib.error
import urllib.parse
import urllib.request

import edge_tts
from dotenv import load_dotenv
from fastapi import Body, Depends, FastAPI, File, Header, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response
from google import genai
from google.genai import types
from groq import Groq
from pydantic import BaseModel, Field
from supabase import Client, create_client

from circuit_renderer import render_circuit_svg
from graph_renderer import render_graph_svg, render_truth_table_svg
from study_config import (
    ALLOWED_IMAGE_MIMES,
    ALLOWED_SVG_TAGS,
    ENGLISH_VOICE,
    FLASH_MODEL_CANDIDATES,
    HARD_CURRENT_RE,
    IMAGE_LIMIT_PER_DAY,
    IMAGE_MODEL_CANDIDATES,
    MAX_AUDIO_UPLOAD_BYTES,
    MAX_IMAGE_UPLOAD_BYTES,
    MIME_TO_EXT,
    RATE_LIMIT_PER_DAY,
    RATE_LIMIT_PER_MINUTE,
    SEARCH_LIMIT_PER_DAY,
    SEARCH_TRIGGER_RE,
    STUDY_CONCEPT_RE,
    SVG_NS,
    SYSTEM_PROMPT,
    TAMIL_VOICES,
    TANGLISH_HINTS,
    VERIFY_DIAGRAM_PROMPT,
    XLINK_NS,
    _increment_rate_row,
    _parse_iso_utc,
    classify_supabase_error,
    clean_markdown_answer,
    clean_spoken_text,
    format_supabase_error,
    format_wait_duration,
    guess_audio_filename,
    is_missing_rpc_error,
    looks_tanglish,
    make_chat_title,
    next_turn_timestamps,
    parse_chat_json,
    redact_secrets,
    sanitize_mermaid_code,
    sanitize_svg,
    should_use_search,
    user_explicitly_requested_ai_image,
)
from wikimedia_client import search_wikimedia_image

logger = logging.getLogger("study_buddy")
if not logger.handlers:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s [%(name)s] %(message)s")
logger.setLevel(logging.INFO)

BASE_DIR = Path(__file__).resolve().parent
PUBLIC_DIR = BASE_DIR / "public"

for env_file in (BASE_DIR / ".env.local", BASE_DIR / ".env"):
    if env_file.is_file():
        load_dotenv(dotenv_path=env_file)

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
GROQ_API_KEY = os.getenv("GROQ_API_KEY", "").strip()
SUPABASE_URL = os.getenv("SUPABASE_URL", "").strip()
SUPABASE_KEY = os.getenv("SUPABASE_KEY", "").strip()
SUPABASE_PUBLISHABLE_KEY = os.getenv("SUPABASE_PUBLISHABLE_KEY", "").strip()
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite").strip() or "gemini-3.5-flash-lite"
GEMINI_SEARCH_MODEL = os.getenv("GEMINI_SEARCH_MODEL", "gemini-3.5-flash-lite").strip() or "gemini-3.5-flash-lite"
GEMINI_IMAGE_MODEL = os.getenv("GEMINI_IMAGE_MODEL", "gemini-3.1-flash-image").strip() or "gemini-3.1-flash-image"
SERVER_PORT = int(os.getenv("PORT", "8000"))


def get_allowed_origins() -> list[str]:
    raw = os.getenv("ALLOWED_ORIGINS", "").strip()
    if raw:
        origins = [
            o.strip().rstrip("/")
            for o in raw.split(",")
            if o.strip() and o.strip() != "*"
        ]
        if origins:
            return origins
    origins = [
        f"http://127.0.0.1:{SERVER_PORT}",
        f"http://localhost:{SERVER_PORT}",
        "http://127.0.0.1:3000",
        "http://localhost:3000",
    ]
    vercel_url = os.getenv("VERCEL_URL", "").strip()
    if vercel_url:
        origins.append(f"https://{vercel_url}")
    return origins


app = FastAPI(title="Study Buddy")

app.add_middleware(
    CORSMiddleware,
    allow_origins=get_allowed_origins(),
    allow_credentials=False,
    allow_methods=["GET", "POST", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type"],
)


class AuthenticatedUser(BaseModel):
    user_id: str
    email: str | None = None


class ChatMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str


class ChatRequest(BaseModel):
    chat_id: str | None = None
    input_mode: Literal["voice", "text"] = "text"
    use_search: bool = True
    messages: list[ChatMessage] = Field(min_length=1)
    image_base64: str | None = None
    image_mime: str | None = None


class CreateChatRequest(BaseModel):
    title: str | None = None


class SpeakRequest(BaseModel):
    text: str
    lang: Literal["tanglish", "english"] = "tanglish"
    ta_voice: Literal["pallavi", "valluvar"] = "pallavi"


def get_gemini_client(timeout_ms: int = 25000) -> genai.Client:
    api_key = os.getenv("GEMINI_API_KEY", "").strip() or GEMINI_API_KEY
    if not api_key:
        raise HTTPException(status_code=500, detail="GEMINI_API_KEY is missing")
    return genai.Client(api_key=api_key, http_options=types.HttpOptions(timeout=timeout_ms))


def get_groq_client() -> Groq:
    api_key = os.getenv("GROQ_API_KEY", "").strip() or GROQ_API_KEY
    if not api_key:
        raise HTTPException(status_code=500, detail="GROQ_API_KEY is missing")
    return Groq(api_key=api_key)


@functools.lru_cache(maxsize=4)
def _cached_supabase_client(url: str, key: str) -> Client:
    return create_client(url, key)


def get_supabase_client() -> Client:
    url = os.getenv("SUPABASE_URL", SUPABASE_URL).strip()
    key = os.getenv("SUPABASE_KEY", SUPABASE_KEY).strip()
    missing = [name for name, val in (("SUPABASE_URL", url), ("SUPABASE_KEY", key)) if not val]
    if missing:
        logger.error("Supabase configuration error [missing_env_var]: missing %s", ", ".join(missing))
        raise HTTPException(
            status_code=503,
            detail="Service busy, try again in a minute.",
        )
    if key.startswith("sb_publishable_"):
        logger.warning("SUPABASE_KEY appears to be a publishable key instead of the secret key.")
    return _cached_supabase_client(url, key)


def verify_supabase_token(token: str) -> AuthenticatedUser:
    if not token:
        raise HTTPException(status_code=401, detail="Authentication required. Please log in.")
    sb = get_supabase_client()
    try:
        resp = sb.auth.get_user(token)
        user = getattr(resp, "user", None)
        user_id = str(getattr(user, "id", "") or "").strip()
        if not user_id:
            raise HTTPException(status_code=401, detail="Invalid or expired session. Please log in again.")
        email = getattr(user, "email", None)
        return AuthenticatedUser(user_id=user_id, email=email)
    except HTTPException:
        raise
    except Exception as exc:
        reason = classify_supabase_error(exc)
        if reason in ("connection_error", "missing_env_var"):
            logger.error("Auth check failed [%s]: %s", reason, redact_secrets(str(exc)), exc_info=True)
            raise HTTPException(status_code=503, detail="Service busy, try again in a minute.") from exc
        raise HTTPException(
            status_code=401,
            detail="Invalid or expired session. Please log in again.",
        ) from exc


async def require_user(authorization: str | None = Header(default=None)) -> AuthenticatedUser:
    if not authorization:
        raise HTTPException(status_code=401, detail="Please log in to continue.")
    parts = authorization.strip().split(" ", 1)
    if len(parts) != 2 or parts[0].lower() != "bearer" or not parts[1].strip():
        raise HTTPException(status_code=401, detail="Invalid authorization header.")
    token = parts[1].strip()
    return await asyncio.to_thread(verify_supabase_token, token)


def _log_and_raise_rate_limit_unavailable(exc: Exception, user_id: str, stage: str) -> None:
    reason = classify_supabase_error(exc)
    logger.error(
        "Rate limit check failed [%s] stage=%s user=%s: %s",
        reason,
        stage,
        user_id,
        redact_secrets(str(exc)),
        exc_info=True,
    )
    raise HTTPException(status_code=503, detail="Service busy, try again in a minute.") from exc


def _raise_rate_limit_exceeded(limit_reason: str, retry_after_sec: int) -> None:
    retry_sec = max(1, int(retry_after_sec))
    wait_str = format_wait_duration(retry_sec)
    if limit_reason == "day_limit":
        detail = f"Daily limit reached ({RATE_LIMIT_PER_DAY} requests per day). Please try again in {wait_str}."
    else:
        detail = f"You are going too fast ({RATE_LIMIT_PER_MINUTE} requests per minute). Please wait {wait_str} and try again."
    raise HTTPException(
        status_code=429,
        detail=detail,
        headers={"Retry-After": str(retry_sec)},
    )


def check_rate_limit(user_id: str) -> None:
    sb = get_supabase_client()

    # 1. Preferred atomic check + increment via PostgreSQL RPC
    try:
        rpc_res = sb.rpc(
            "check_and_increment_rate_limit",
            {
                "p_user_id": user_id,
                "p_kind": "api",
                "p_minute_limit": RATE_LIMIT_PER_MINUTE,
                "p_day_limit": RATE_LIMIT_PER_DAY,
            },
        ).execute()
    except Exception as exc:
        if not is_missing_rpc_error(exc):
            _log_and_raise_rate_limit_unavailable(exc, user_id, "rpc")
        logger.warning(
            "Rate limit RPC missing [function_missing]; falling back to rate_limits table: %s",
            redact_secrets(str(exc)),
        )
    else:
        rows = getattr(rpc_res, "data", None)
        row = rows[0] if isinstance(rows, list) and rows else (rows if isinstance(rows, dict) else None)
        if isinstance(row, dict) and "allowed" in row:
            if not bool(row.get("allowed")):
                _raise_rate_limit_exceeded(
                    str(row.get("limit_reason") or "minute_limit"),
                    int(row.get("retry_after_seconds") or 1),
                )
            return
        logger.error("Rate limit RPC returned invalid payload user=%s payload=%r", user_id, rows)
        raise HTTPException(status_code=503, detail="Service busy, try again in a minute.")

    # 2. Fallback query path against public.rate_limits (still fails closed on any error)
    now = datetime.now(timezone.utc)
    day_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    minute_start = now.replace(second=0, microsecond=0)

    try:
        rows = (
            sb.table("rate_limits")
            .select("id,user_id,kind,window_start,count")
            .eq("user_id", user_id)
            .eq("kind", "api")
            .gte("window_start", day_start.isoformat())
            .execute()
            .data
            or []
        )
    except Exception as exc:
        _log_and_raise_rate_limit_unavailable(exc, user_id, "select")

    api_rows = []
    for r in rows:
        ws = _parse_iso_utc(str(r.get("window_start")))
        api_rows.append((ws, r))

    day_count = sum(int(r.get("count") or 0) for _, r in api_rows)
    if day_count >= RATE_LIMIT_PER_DAY:
        next_day = day_start + timedelta(days=1)
        retry_sec = max(1, int((next_day - now).total_seconds() + 0.999))
        _raise_rate_limit_exceeded("day_limit", retry_sec)

    minute_row = next((r for ws, r in api_rows if ws == minute_start), None)
    minute_count = int(minute_row.get("count") or 0) if minute_row else 0
    if minute_count >= RATE_LIMIT_PER_MINUTE:
        next_min = minute_start + timedelta(minutes=1)
        retry_sec = max(1, int((next_min - now).total_seconds() + 0.999))
        _raise_rate_limit_exceeded("minute_limit", retry_sec)

    try:
        _increment_rate_row(sb, user_id, minute_start.isoformat(), "api", minute_row, True)
    except Exception as exc:
        _log_and_raise_rate_limit_unavailable(exc, user_id, "write")


async def require_rate_limited_user(
    user: AuthenticatedUser = Depends(require_user),
) -> AuthenticatedUser:
    await asyncio.to_thread(check_rate_limit, user.user_id)
    return user


def try_consume_daily_quota(user_id: str, kind: str, daily_limit: int) -> bool:
    """Atomically check and increment a daily per-user quota (e.g. search, image)."""
    try:
        sb = get_supabase_client()
    except HTTPException:
        return False

    try:
        rpc_res = sb.rpc(
            "check_and_increment_rate_limit",
            {
                "p_user_id": user_id,
                "p_kind": kind,
                "p_minute_limit": daily_limit,
                "p_day_limit": daily_limit,
            },
        ).execute()
    except Exception as exc:
        if not is_missing_rpc_error(exc):
            logger.error(
                "Quota check failed kind=%s [%s] stage=rpc user=%s: %s",
                kind,
                classify_supabase_error(exc),
                user_id,
                redact_secrets(str(exc)),
                exc_info=True,
            )
            return False
    else:
        rows = getattr(rpc_res, "data", None)
        row = rows[0] if isinstance(rows, list) and rows else (rows if isinstance(rows, dict) else None)
        if isinstance(row, dict) and "allowed" in row:
            return bool(row.get("allowed"))
        return False

    now = datetime.now(timezone.utc)
    day_start = now.replace(hour=0, minute=0, second=0, microsecond=0)

    try:
        rows = (
            sb.table("rate_limits")
            .select("id,user_id,kind,window_start,count")
            .eq("user_id", user_id)
            .eq("kind", kind)
            .gte("window_start", day_start.isoformat())
            .execute()
            .data
            or []
        )
    except Exception as exc:
        logger.error(
            "Quota check failed kind=%s [%s] stage=select user=%s: %s",
            kind,
            classify_supabase_error(exc),
            user_id,
            redact_secrets(str(exc)),
            exc_info=True,
        )
        return False

    existing = rows[0] if rows else None
    current_count = int(existing.get("count") or 0) if existing else 0
    if current_count >= daily_limit:
        return False

    try:
        _increment_rate_row(sb, user_id, day_start.isoformat(), kind, existing, True)
    except Exception as exc:
        logger.error(
            "Quota check failed kind=%s [%s] stage=write user=%s: %s",
            kind,
            classify_supabase_error(exc),
            user_id,
            redact_secrets(str(exc)),
            exc_info=True,
        )
        return False
    return True


def try_consume_search_quota(user_id: str) -> bool:
    return try_consume_daily_quota(user_id, "search", SEARCH_LIMIT_PER_DAY)


def persist_chat_turn(
    user_id: str,
    chat_id: str | None,
    user_text: str,
    answer: str,
    lang: str,
    diagram_svg: str | None = None,
    image_url: str | None = None,
    visual_meta: dict[str, Any] | None = None,
    chat_title_hint: str | None = None,
) -> tuple[str, str]:
    sb = get_supabase_client()
    derived_title = make_chat_title(chat_title_hint or user_text)
    active_title = derived_title

    if chat_id:
        existing = (
            sb.table("chats")
            .select("id,title,user_id")
            .eq("id", chat_id)
            .eq("user_id", user_id)
            .limit(1)
            .execute()
        )
        if not existing.data:
            raise HTTPException(status_code=404, detail="Chat not found.")
        current_title = (existing.data[0].get("title") or "").strip()
        if not current_title or current_title.lower() == "new chat":
            (
                sb.table("chats")
                .update({"title": derived_title})
                .eq("id", chat_id)
                .eq("user_id", user_id)
                .execute()
            )
            active_title = derived_title
        else:
            active_title = current_title
    else:
        created = sb.table("chats").insert({"title": derived_title, "user_id": user_id}).execute()
        if not created.data:
            raise RuntimeError("Failed to create chat record in Supabase.")
        chat_id = created.data[0]["id"]
        active_title = created.data[0].get("title") or derived_title

    t_user, t_ai = next_turn_timestamps()
    meta_payload = visual_meta or None

    rows_full = [
        {
            "chat_id": chat_id,
            "role": "user",
            "content": user_text,
            "lang": lang,
            "diagram_svg": None,
            "image_url": None,
            "visual_meta": None,
            "created_at": t_user,
        },
        {
            "chat_id": chat_id,
            "role": "assistant",
            "content": answer,
            "lang": lang,
            "diagram_svg": diagram_svg,
            "image_url": image_url,
            "visual_meta": meta_payload,
            "created_at": t_ai,
        },
    ]
    try:
        sb.table("messages").insert(rows_full).execute()
    except Exception as exc:
        msg = str(exc).lower()
        if "visual_meta" in msg or "42703" in msg or "pgrst204" in msg:
            rows_no_meta = [
                {k: v for k, v in r.items() if k != "visual_meta"}
                for r in rows_full
            ]
            try:
                sb.table("messages").insert(rows_no_meta).execute()
            except Exception as exc2:
                msg2 = str(exc2).lower()
                if any(k in msg2 for k in ("42703", "pgrst204", "diagram_svg", "image_url")):
                    rows_basic = [
                        {
                            "chat_id": chat_id,
                            "role": "user",
                            "content": user_text,
                            "lang": lang,
                            "created_at": t_user,
                        },
                        {
                            "chat_id": chat_id,
                            "role": "assistant",
                            "content": answer,
                            "lang": lang,
                            "created_at": t_ai,
                        },
                    ]
                    sb.table("messages").insert(rows_basic).execute()
                else:
                    raise
        else:
            raise
    return chat_id, active_title


def _decode_and_validate_image(
    image_base64: str | None,
    image_mime: str | None,
) -> tuple[bytes | None, str | None]:
    if not image_base64 or not image_base64.strip():
        return None, None

    raw = image_base64.strip()
    mime = (image_mime or "").strip().lower()
    if raw.startswith("data:"):
        header, _, b64_part = raw.partition(",")
        if not b64_part:
            raise HTTPException(status_code=400, detail="Could not read the uploaded image.")
        match = re.match(r"data:([^;]+);base64", header, re.IGNORECASE)
        if match and not mime:
            mime = match.group(1).strip().lower()
        raw = b64_part.strip()

    if mime == "image/jpg":
        mime = "image/jpeg"
    if not mime:
        mime = "image/jpeg"
    if mime not in ALLOWED_IMAGE_MIMES:
        raise HTTPException(status_code=400, detail="Please upload a PNG, JPG, or WEBP image.")

    max_b64_chars = (MAX_IMAGE_UPLOAD_BYTES * 4 // 3) + 1024
    if len(raw) > max_b64_chars:
        raise HTTPException(
            status_code=413,
            detail="Image is too large. Please keep uploaded images under 2 MB.",
        )

    try:
        img_bytes = base64.b64decode(raw, validate=True)
    except Exception as exc:
        raise HTTPException(
            status_code=400,
            detail="Could not decode the uploaded image. Please try another file.",
        ) from exc

    if len(img_bytes) > MAX_IMAGE_UPLOAD_BYTES:
        raise HTTPException(
            status_code=413,
            detail="Image is too large. Please keep uploaded images under 2 MB.",
        )
    if len(img_bytes) < 32:
        raise HTTPException(status_code=400, detail="Uploaded image appears empty or corrupted.")

    is_png = img_bytes.startswith(b"\x89PNG\r\n\x1a\n")
    is_jpeg = img_bytes.startswith(b"\xff\xd8\xff")
    is_webp = img_bytes.startswith(b"RIFF") and img_bytes[8:12] == b"WEBP"
    if not (is_png or is_jpeg or is_webp):
        raise HTTPException(status_code=400, detail="Unsupported image format. Please use PNG, JPG, or WEBP.")

    actual_mime = "image/png" if is_png else ("image/webp" if is_webp else "image/jpeg")
    return img_bytes, actual_mime


def _build_gemini_contents(
    messages: list[ChatMessage],
    image_bytes: bytes | None = None,
    image_mime: str | None = None,
) -> list[types.Content]:
    contents: list[types.Content] = []
    default_img_prompt = (
        "Carefully examine this image. Read every formula, problem statement, circuit schematic, "
        "graph, table, or note in the image, and explain or solve it step by step. "
        "If any part is blurry or unreadable, clearly say what is unclear and ask for a clearer photo."
    )
    last_idx = len(messages) - 1
    for idx, msg in enumerate(messages):
        text = msg.content.strip()
        is_last_user = idx == last_idx and msg.role == "user"
        if not text and not (is_last_user and image_bytes):
            continue
        role = "user" if msg.role == "user" else "model"
        parts: list[types.Part] = []
        if is_last_user and image_bytes and image_mime:
            prompt_text = text or default_img_prompt
            parts.append(types.Part.from_text(text=prompt_text))
            parts.append(types.Part.from_bytes(data=image_bytes, mime_type=image_mime))
        else:
            parts.append(types.Part.from_text(text=text))
        contents.append(types.Content(role=role, parts=parts))

    if not contents or contents[-1].role != "user":
        raise HTTPException(status_code=400, detail="Latest message must be from the user.")
    return contents


def _get_flash_candidates() -> list[tuple[str, dict | None]]:
    primary = os.getenv("GEMINI_MODEL", "").strip() or GEMINI_MODEL
    candidates: list[tuple[str, dict | None]] = [(primary, None)]
    for model_name, tc in FLASH_MODEL_CANDIDATES:
        if model_name != primary:
            candidates.append((model_name, tc))
    return candidates


def call_gemini_chat(
    messages: list[ChatMessage],
    image_bytes: bytes | None = None,
    image_mime: str | None = None,
) -> dict:
    client = get_gemini_client(timeout_ms=25000)
    contents = _build_gemini_contents(messages, image_bytes=image_bytes, image_mime=image_mime)
    latest_user_text = messages[-1].content.strip()
    last_error: Exception | None = None
    for model_name, thinking_kwargs in _get_flash_candidates():
        try:
            cfg_kwargs: dict = {
                "system_instruction": SYSTEM_PROMPT,
                "response_mime_type": "application/json",
                "temperature": 0.6,
            }
            if thinking_kwargs:
                cfg_kwargs["thinking_config"] = types.ThinkingConfig(**thinking_kwargs)
            response = client.models.generate_content(
                model=model_name,
                contents=contents,
                config=types.GenerateContentConfig(**cfg_kwargs),
            )
            raw = response.text or ""
            if raw.strip():
                return parse_chat_json(raw, latest_user_text)
        except Exception as exc:
            last_error = exc
            err_str = str(exc).lower()
            if any(k in err_str for k in ("404", "not found", "not supported", "503", "504", "unavailable", "deadline", "timeout", "429")):
                continue
            raise

    raise RuntimeError(f"Gemini request failed: {redact_secrets(str(last_error))}")


def _extract_grounding_sources(response) -> list[dict[str, str]]:
    sources: list[dict[str, str]] = []
    seen: set[str] = set()
    for cand in getattr(response, "candidates", None) or []:
        gm = getattr(cand, "grounding_metadata", None)
        for chunk in getattr(gm, "grounding_chunks", None) or []:
            web = getattr(chunk, "web", None)
            uri = str(getattr(web, "uri", "") or "").strip() if web else ""
            if not (uri.startswith("https://") or uri.startswith("http://")) or uri in seen:
                continue
            seen.add(uri)
            title = str(getattr(web, "title", "") or "").strip() or uri
            sources.append({"title": title, "url": uri})
            if len(sources) >= 5:
                return sources
    return sources


def call_gemini_with_search(
    messages: list[ChatMessage],
    image_bytes: bytes | None = None,
    image_mime: str | None = None,
) -> tuple[dict, list[dict[str, str]]]:
    client = get_gemini_client(timeout_ms=25000)
    contents = _build_gemini_contents(messages, image_bytes=image_bytes, image_mime=image_mime)
    latest_user_text = messages[-1].content.strip()
    search_model = os.getenv("GEMINI_SEARCH_MODEL", "").strip() or GEMINI_SEARCH_MODEL
    response = client.models.generate_content(
        model=search_model,
        contents=contents,
        config=types.GenerateContentConfig(
            system_instruction=SYSTEM_PROMPT,
            tools=[types.Tool(google_search=types.GoogleSearch())],
            temperature=0.4,
        ),
    )
    raw = response.text or ""
    if not raw.strip():
        raise RuntimeError("Empty search response")
    reply = parse_chat_json(raw, latest_user_text)
    sources = _extract_grounding_sources(response)
    return reply, sources


def _get_image_candidates() -> list[str]:
    primary = os.getenv("GEMINI_IMAGE_MODEL", "").strip() or GEMINI_IMAGE_MODEL
    ordered: list[str] = []
    for name in [primary, *IMAGE_MODEL_CANDIDATES]:
        if name and name not in ordered:
            ordered.append(name)
    return ordered


def generate_concept_image(prompt: str) -> tuple[str | None, str | None]:
    client = get_gemini_client(timeout_ms=30000)
    last_err: Exception | None = None

    for model_name in _get_image_candidates():
        try:
            resp = client.models.generate_content(
                model=model_name,
                contents=prompt,
                config=types.GenerateContentConfig(response_modalities=["IMAGE"]),
            )
            candidates = getattr(resp, "candidates", None) or []
            for cand in candidates:
                parts = getattr(getattr(cand, "content", None), "parts", None) or []
                for part in parts:
                    inline = getattr(part, "inline_data", None)
                    data = getattr(inline, "data", None) if inline else None
                    if data:
                        mime = (getattr(inline, "mime_type", None) or "image/png").lower()
                        b64 = base64.b64encode(data).decode("ascii")
                        return f"data:{mime};base64,{b64}", None
        except Exception as exc:
            last_err = exc
            logger.error(
                "AI image generation failed model=%s: %s",
                model_name,
                redact_secrets(str(exc)),
                exc_info=True,
            )
            continue

    err_str = str(last_err or "").lower()
    if "429" in err_str or "quota" in err_str or "resource_exhausted" in err_str:
        return None, "Image generation free quota is full right now, so here is the explanation instead."
    return None, "Could not generate a picture right now, so here is the explanation instead."


def verify_and_fix_diagram_spec(user_text: str, reply: dict) -> dict:
    """Ask Gemini once to verify component connections, values, and syntax before rendering."""
    visual_type = reply.get("visual_type")
    if visual_type not in {"circuit", "mermaid", "graph", "truth_table"}:
        return reply

    spec_key_map = {
        "circuit": "circuit_spec",
        "mermaid": "mermaid_code",
        "graph": "graph_spec",
        "truth_table": "truth_table_spec",
    }
    spec_key = spec_key_map[visual_type]
    current_spec = reply.get(spec_key)
    if not current_spec:
        return reply

    payload = {
        "question": user_text,
        "visual_type": visual_type,
        "spec": current_spec,
        "answer_excerpt": (reply.get("answer") or "")[:700],
    }

    client = get_gemini_client(timeout_ms=12000)
    last_exc: Exception | None = None
    for model_name, thinking_kwargs in _get_flash_candidates()[:2]:
        try:
            cfg_kwargs: dict = {
                "system_instruction": VERIFY_DIAGRAM_PROMPT,
                "response_mime_type": "application/json",
                "temperature": 0.1,
            }
            if thinking_kwargs:
                cfg_kwargs["thinking_config"] = types.ThinkingConfig(**thinking_kwargs)
            resp = client.models.generate_content(
                model=model_name,
                contents=json.dumps(payload, ensure_ascii=False),
                config=types.GenerateContentConfig(**cfg_kwargs),
            )
            raw = (resp.text or "").strip()
            if not raw:
                return reply
            if raw.startswith("```"):
                raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw, flags=re.IGNORECASE).strip()
            verified = json.loads(raw)
            if not isinstance(verified, dict):
                return reply

            updated = dict(reply)
            if visual_type == "mermaid":
                candidate = verified.get("mermaid_code") or verified.get("spec")
                clean = sanitize_mermaid_code(candidate if isinstance(candidate, str) else None)
                if clean:
                    updated["mermaid_code"] = clean
            else:
                candidate = verified.get(spec_key) or verified.get("spec")
                if isinstance(candidate, dict) and candidate:
                    updated[spec_key] = candidate
            return updated
        except Exception as exc:
            last_exc = exc
            err_str = str(exc).lower()
            if any(k in err_str for k in ("404", "not found", "503", "504", "unavailable", "deadline", "timeout", "429")):
                continue
            break

    logger.warning(
        "Diagram verification skipped visual_type=%s: %s",
        visual_type,
        redact_secrets(str(last_exc)),
    )
    return reply


def _resolve_visual_artifacts(user_id: str, user_text: str, reply: dict) -> dict[str, Any]:
    """Verify diagram specs and render deterministic SVG / Mermaid / Wikimedia / gated AI photo."""
    verified = verify_and_fix_diagram_spec(user_text, reply)
    visual_type = verified.get("visual_type")

    diagram_svg: str | None = None
    circuit_netlist: list[str] = []
    circuit_title: str | None = None
    mermaid_code: str | None = None
    image_url: str | None = None
    image_error: str | None = None
    photo_meta: dict[str, str] | None = None

    if visual_type == "circuit" and isinstance(verified.get("circuit_spec"), dict):
        raw_svg, circuit_netlist, circuit_title = render_circuit_svg(verified["circuit_spec"])
        diagram_svg = sanitize_svg(raw_svg)
    elif visual_type == "graph" and isinstance(verified.get("graph_spec"), dict):
        diagram_svg = sanitize_svg(render_graph_svg(verified["graph_spec"]))
    elif visual_type == "truth_table" and isinstance(verified.get("truth_table_spec"), dict):
        diagram_svg = sanitize_svg(render_truth_table_svg(verified["truth_table_spec"]))
    elif visual_type == "mermaid" and verified.get("mermaid_code"):
        mermaid_code = sanitize_mermaid_code(verified.get("mermaid_code"))
    elif visual_type == "wikimedia_photo":
        query = verified.get("wikimedia_query") or user_text
        photo_meta = search_wikimedia_image(query)
        if photo_meta and photo_meta.get("url"):
            image_url = photo_meta["url"]
        else:
            image_error = "No matching open-license reference photo was found on Wikimedia Commons."
    elif (
        visual_type == "ai_image"
        and verified.get("image_prompt")
        and user_explicitly_requested_ai_image(user_text)
    ):
        if not try_consume_daily_quota(user_id, "image", IMAGE_LIMIT_PER_DAY):
            image_error = (
                f"You have reached today's AI picture limit ({IMAGE_LIMIT_PER_DAY}/day), "
                "so here is the explanation instead."
            )
        else:
            image_url, image_error = generate_concept_image(verified["image_prompt"])

    if not diagram_svg and not mermaid_code and not image_url and verified.get("diagram_svg"):
        diagram_svg = sanitize_svg(verified.get("diagram_svg"))

    return {
        "diagram_svg": diagram_svg,
        "circuit_netlist": circuit_netlist,
        "circuit_title": circuit_title,
        "mermaid_code": mermaid_code,
        "image_url": image_url,
        "image_error": image_error,
        "photo_meta": photo_meta,
    }


@app.get("/")
async def index():
    index_path = PUBLIC_DIR / "index.html"
    if not index_path.exists():
        raise HTTPException(status_code=404, detail="public/index.html not found")
    return FileResponse(index_path, headers={"Cache-Control": "no-store"})


@app.get("/assets/{filename}")
async def serve_local_asset(filename: str):
    if not re.fullmatch(r"[a-zA-Z0-9._-]+", filename):
        raise HTTPException(status_code=400, detail="Invalid asset name")
    asset_path = PUBLIC_DIR / "assets" / filename
    if not asset_path.is_file():
        raise HTTPException(status_code=404, detail="Asset not found")
    return FileResponse(asset_path)


@app.get("/styles.css")
async def serve_styles():
    path = PUBLIC_DIR / "styles.css"
    if not path.is_file():
        raise HTTPException(status_code=404, detail="styles.css not found")
    return FileResponse(path, headers={"Cache-Control": "no-store"})


@app.get("/auth.js")
async def serve_auth_js():
    path = PUBLIC_DIR / "auth.js"
    if not path.is_file():
        raise HTTPException(status_code=404, detail="auth.js not found")
    return FileResponse(path, headers={"Cache-Control": "no-store"})


@app.get("/app.js")
async def serve_app_js():
    path = PUBLIC_DIR / "app.js"
    if not path.is_file():
        raise HTTPException(status_code=404, detail="app.js not found")
    return FileResponse(path, headers={"Cache-Control": "no-store"})


@app.get("/api/health")
async def health():
    def _check():
        sb = get_supabase_client()
        try:
            sb.table("rate_limits").select("id,user_id,kind,window_start,count").limit(1).execute()
            return True, "ok", "ok", None
        except Exception as exc:
            reason = classify_supabase_error(exc)
            logger.error(
                "Health check failed [%s]: %s",
                reason,
                redact_secrets(str(exc)),
                exc_info=True,
            )
            supabase_state = "error"
            if reason in ("table_missing", "wrong_column", "auth_error"):
                try:
                    sb.table("chats").select("id").limit(1).execute()
                    supabase_state = "ok"
                except Exception:
                    supabase_state = "error"
            return False, supabase_state, reason, None

    try:
        healthy, sb_state, rl_state, _ = await asyncio.to_thread(_check)
    except HTTPException:
        return JSONResponse(
            status_code=503,
            content={"status": "error", "supabase": "error", "rate_limits": "missing_env_var"},
        )

    if healthy:
        return {"status": "ok", "supabase": sb_state, "rate_limits": rl_state}
    return JSONResponse(
        status_code=503,
        content={"status": "error", "supabase": sb_state, "rate_limits": rl_state},
    )


@app.get("/api/auth-config")
async def auth_config():
    url = os.getenv("SUPABASE_URL", "").strip() or SUPABASE_URL
    pub_key = os.getenv("SUPABASE_PUBLISHABLE_KEY", "").strip() or SUPABASE_PUBLISHABLE_KEY
    if not url or not pub_key:
        raise HTTPException(
            status_code=503,
            detail="SUPABASE_PUBLISHABLE_KEY is not configured.",
        )
    return {
        "supabase_url": url,
        "supabase_publishable_key": pub_key,
    }


def _extract_bearer_from_header(authorization: str | None) -> str | None:
    if not authorization or not authorization.lower().startswith("bearer "):
        return None
    token = authorization[7:].strip()
    return token or None


async def _proxy_supabase_auth(
    method: str,
    auth_path: str,
    payload: dict[str, Any] | None = None,
    query: dict[str, str] | None = None,
    bearer_token: str | None = None,
) -> JSONResponse:
    """Proxy frontend auth operations to Supabase Auth using ONLY SUPABASE_PUBLISHABLE_KEY."""
    base_url = (os.getenv("SUPABASE_URL", "").strip() or SUPABASE_URL).rstrip("/")
    pub_key = os.getenv("SUPABASE_PUBLISHABLE_KEY", "").strip() or SUPABASE_PUBLISHABLE_KEY
    if not base_url or not pub_key:
        raise HTTPException(status_code=503, detail="Authentication is not configured on the server.")

    target = f"{base_url}/auth/v1{auth_path}"
    if query:
        clean_q = {k: v for k, v in query.items() if v}
        if clean_q:
            target = f"{target}?{urllib.parse.urlencode(clean_q)}"

    headers: dict[str, str] = {
        "apikey": pub_key,
        "Accept": "application/json",
    }
    body_bytes: bytes | None = None
    if payload is not None:
        headers["Content-Type"] = "application/json"
        body_bytes = json.dumps(payload).encode("utf-8")
    if bearer_token:
        headers["Authorization"] = f"Bearer {bearer_token}"

    def _call() -> tuple[int, dict[str, Any]]:
        req = urllib.request.Request(target, data=body_bytes, headers=headers, method=method.upper())
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                raw = resp.read().decode("utf-8", errors="replace").strip()
                parsed = json.loads(raw) if raw else {}
                return resp.status, (parsed if isinstance(parsed, dict) else {})
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode("utf-8", errors="replace").strip()
            try:
                parsed = json.loads(raw) if raw else {}
            except Exception:
                parsed = {"msg": raw or "Authentication request failed."}
            return exc.code, (parsed if isinstance(parsed, dict) else {"msg": str(parsed)})

    try:
        status_code, data = await asyncio.to_thread(_call)
        return JSONResponse(
            status_code=status_code,
            content=data,
            headers={"Cache-Control": "no-store"},
        )
    except Exception as exc:
        logger.error("Auth proxy upstream error path=%s: %s", auth_path, redact_secrets(str(exc)))
        return JSONResponse(
            status_code=503,
            content={"msg": "Authentication service is temporarily unreachable. Please try again."},
            headers={"Cache-Control": "no-store"},
        )


@app.post("/api/auth/login")
async def auth_login(payload: dict[str, Any] = Body(...)):
    return await _proxy_supabase_auth(
        "POST",
        "/token",
        {"email": str(payload.get("email") or "").strip(), "password": str(payload.get("password") or "")},
        query={"grant_type": "password"},
    )


@app.post("/api/auth/signup")
async def auth_signup(payload: dict[str, Any] = Body(...)):
    redirect_to = str(payload.get("redirect_to") or "").strip()
    return await _proxy_supabase_auth(
        "POST",
        "/signup",
        {"email": str(payload.get("email") or "").strip(), "password": str(payload.get("password") or "")},
        query={"redirect_to": redirect_to} if redirect_to else None,
    )


@app.post("/api/auth/refresh")
async def auth_refresh(payload: dict[str, Any] = Body(...)):
    return await _proxy_supabase_auth(
        "POST",
        "/token",
        {"refresh_token": str(payload.get("refresh_token") or "")},
        query={"grant_type": "refresh_token"},
    )


@app.post("/api/auth/recover")
async def auth_recover(payload: dict[str, Any] = Body(...)):
    email = str(payload.get("email") or "").strip()
    redirect_to = str(payload.get("redirect_to") or "").strip()
    body = {"email": email}
    if redirect_to:
        body["redirect_to"] = redirect_to
    return await _proxy_supabase_auth(
        "POST",
        "/recover",
        body,
        query={"redirect_to": redirect_to} if redirect_to else None,
    )


@app.post("/api/auth/logout")
async def auth_logout(authorization: str | None = Header(default=None)):
    token = _extract_bearer_from_header(authorization)
    if not token:
        return JSONResponse(status_code=204, content=None, headers={"Cache-Control": "no-store"})
    return await _proxy_supabase_auth("POST", "/logout", None, bearer_token=token)


@app.put("/api/auth/user")
async def auth_update_user(
    payload: dict[str, Any] = Body(...),
    authorization: str | None = Header(default=None),
):
    token = _extract_bearer_from_header(authorization)
    if not token:
        raise HTTPException(status_code=401, detail="Authentication required.")
    return await _proxy_supabase_auth(
        "PUT",
        "/user",
        {"password": str(payload.get("password") or "")},
        bearer_token=token,
    )


@app.post("/api/auth/verify")
async def auth_verify(payload: dict[str, Any] = Body(...)):
    return await _proxy_supabase_auth(
        "POST",
        "/verify",
        {
            "token_hash": str(payload.get("token_hash") or ""),
            "type": str(payload.get("type") or "recovery"),
        },
    )


@app.get("/api/chats")
async def list_chats(user: AuthenticatedUser = Depends(require_user)):
    def _run():
        sb = get_supabase_client()
        res = (
            sb.table("chats")
            .select("id,title,created_at,user_id")
            .eq("user_id", user.user_id)
            .order("created_at", desc=True)
            .execute()
        )
        return [
            {"id": r["id"], "title": r.get("title"), "created_at": r.get("created_at")}
            for r in (res.data or [])
            if r.get("user_id") == user.user_id
        ]

    try:
        return await asyncio.to_thread(_run)
    except HTTPException:
        raise
    except Exception as exc:
        raise format_supabase_error(exc, "loading chats") from exc


@app.post("/api/chats")
async def create_chat(
    req: CreateChatRequest | None = Body(default=None),
    user: AuthenticatedUser = Depends(require_user),
):
    title = make_chat_title(req.title) if (req and req.title and req.title.strip()) else "New chat"

    def _run():
        sb = get_supabase_client()
        res = sb.table("chats").insert({"title": title, "user_id": user.user_id}).execute()
        if not res.data:
            raise RuntimeError("No row returned from Supabase.")
        row = res.data[0]
        return {"id": row["id"], "title": row.get("title"), "created_at": row.get("created_at")}

    try:
        return await asyncio.to_thread(_run)
    except HTTPException:
        raise
    except Exception as exc:
        raise format_supabase_error(exc, "creating chat") from exc


@app.get("/api/chats/{chat_id}/messages")
async def get_chat_messages(
    chat_id: str,
    user: AuthenticatedUser = Depends(require_user),
):
    def _run():
        sb = get_supabase_client()
        chat_row = (
            sb.table("chats")
            .select("id,user_id")
            .eq("id", chat_id)
            .eq("user_id", user.user_id)
            .limit(1)
            .execute()
        )
        if not chat_row.data or chat_row.data[0].get("user_id") != user.user_id:
            raise HTTPException(status_code=404, detail="Chat not found.")
        try:
            res = (
                sb.table("messages")
                .select("id,chat_id,role,content,lang,diagram_svg,image_url,visual_meta,created_at")
                .eq("chat_id", chat_id)
                .order("created_at", desc=False)
                .execute()
            )
        except Exception as exc:
            msg = str(exc).lower()
            if "visual_meta" in msg or "42703" in msg or "pgrst204" in msg:
                try:
                    res = (
                        sb.table("messages")
                        .select("id,chat_id,role,content,lang,diagram_svg,image_url,created_at")
                        .eq("chat_id", chat_id)
                        .order("created_at", desc=False)
                        .execute()
                    )
                except Exception as exc2:
                    msg2 = str(exc2).lower()
                    if any(k in msg2 for k in ("42703", "pgrst204", "diagram_svg", "image_url")):
                        res = (
                            sb.table("messages")
                            .select("id,chat_id,role,content,lang,created_at")
                            .eq("chat_id", chat_id)
                            .order("created_at", desc=False)
                            .execute()
                        )
                    else:
                        raise
            else:
                raise
        return res.data or []

    try:
        return await asyncio.to_thread(_run)
    except HTTPException:
        raise
    except Exception as exc:
        raise format_supabase_error(exc, "loading messages") from exc


@app.delete("/api/chats/{chat_id}")
async def delete_chat(
    chat_id: str,
    user: AuthenticatedUser = Depends(require_user),
):
    def _run():
        sb = get_supabase_client()
        chat_row = (
            sb.table("chats")
            .select("id,user_id")
            .eq("id", chat_id)
            .eq("user_id", user.user_id)
            .limit(1)
            .execute()
        )
        if not chat_row.data or chat_row.data[0].get("user_id") != user.user_id:
            raise HTTPException(status_code=404, detail="Chat not found.")
        sb.table("messages").delete().eq("chat_id", chat_id).execute()
        sb.table("chats").delete().eq("id", chat_id).eq("user_id", user.user_id).execute()
        return {"deleted": True, "id": chat_id}

    try:
        return await asyncio.to_thread(_run)
    except HTTPException:
        raise
    except Exception as exc:
        raise format_supabase_error(exc, "deleting chat") from exc


@app.post("/api/transcribe")
async def transcribe(
    file: UploadFile = File(...),
    _user: AuthenticatedUser = Depends(require_rate_limited_user),
):
    audio_bytes = await file.read()
    if not audio_bytes or len(audio_bytes) < 100:
        raise HTTPException(status_code=400, detail="Recorded audio is empty.")
    if len(audio_bytes) > MAX_AUDIO_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="Recording is too large. Please keep voice clips under 30 seconds.")

    filename = guess_audio_filename(file.filename, file.content_type)
    client = get_groq_client()

    def _run_transcription() -> str:
        result = client.audio.transcriptions.create(
            file=(filename, audio_bytes),
            model="whisper-large-v3-turbo",
            response_format="json",
        )
        return (getattr(result, "text", None) or "").strip()

    try:
        text = await asyncio.to_thread(_run_transcription)
        return {"text": text}
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(
            status_code=502,
            detail=f"Speech transcription failed: {redact_secrets(str(exc))}",
        ) from exc


@app.post("/api/chat")
async def chat(
    req: ChatRequest,
    user: AuthenticatedUser = Depends(require_rate_limited_user),
):
    raw_user_text = (req.messages[-1].content or "").strip() if req.messages else ""
    img_bytes, img_mime = _decode_and_validate_image(req.image_base64, req.image_mime)
    if not raw_user_text and not img_bytes:
        raise HTTPException(status_code=400, detail="Please type a question or attach an image.")

    effective_question = raw_user_text or "Solve or explain what is shown in this image step by step."

    if req.chat_id:
        def _verify_owner():
            sb = get_supabase_client()
            row = (
                sb.table("chats")
                .select("id,user_id")
                .eq("id", req.chat_id)
                .eq("user_id", user.user_id)
                .limit(1)
                .execute()
            )
            if not row.data or row.data[0].get("user_id") != user.user_id:
                raise HTTPException(status_code=404, detail="Chat not found.")

        try:
            await asyncio.to_thread(_verify_owner)
        except HTTPException:
            raise
        except Exception as exc:
            raise format_supabase_error(exc, "verifying chat") from exc

    used_search = False
    sources: list[dict[str, str]] = []
    search_note: str | None = None
    reply: dict | None = None

    if req.use_search and raw_user_text and should_use_search(raw_user_text):
        has_search_quota = await asyncio.to_thread(try_consume_search_quota, user.user_id)
        if not has_search_quota:
            search_note = f"You have reached today's web search limit ({SEARCH_LIMIT_PER_DAY}/day), so I answered without searching the web."
        else:
            try:
                reply, sources = await asyncio.to_thread(
                    call_gemini_with_search, req.messages, img_bytes, img_mime
                )
                if reply and reply.get("answer"):
                    used_search = True
                else:
                    reply = None
            except Exception:
                reply = None
                sources = []
                used_search = False
                search_note = "Web search is unavailable right now, so I answered without searching."

    if reply is None:
        try:
            reply = await asyncio.to_thread(call_gemini_chat, req.messages, img_bytes, img_mime)
            if not reply["answer"]:
                raise RuntimeError("Empty response from Gemini.")
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(
                status_code=502,
                detail=f"AI reply failed: {redact_secrets(str(exc))}",
            ) from exc

    visuals = await asyncio.to_thread(_resolve_visual_artifacts, user.user_id, effective_question, reply)
    safe_diagram_svg = visuals["diagram_svg"]
    circuit_netlist = visuals["circuit_netlist"]
    circuit_title = visuals["circuit_title"]
    mermaid_code = visuals["mermaid_code"]
    image_url = visuals["image_url"]
    image_error = visuals["image_error"]
    photo_meta = visuals["photo_meta"]

    if img_bytes:
        user_db_text = f"{raw_user_text}\n[image attached]" if raw_user_text else "[image attached]"
    else:
        user_db_text = raw_user_text

    visual_meta: dict[str, Any] = {}
    if circuit_netlist:
        visual_meta["circuit_netlist"] = circuit_netlist
    if circuit_title:
        visual_meta["circuit_title"] = circuit_title
    if mermaid_code:
        visual_meta["mermaid_code"] = mermaid_code
    if photo_meta:
        visual_meta["photo_meta"] = photo_meta
    if used_search:
        visual_meta["used_search"] = True
    if sources:
        visual_meta["sources"] = sources

    try:
        chat_id, title = await asyncio.to_thread(
            persist_chat_turn,
            user.user_id,
            req.chat_id,
            user_db_text,
            reply["answer"],
            reply["lang"],
            safe_diagram_svg,
            image_url,
            visual_meta,
            raw_user_text or "Image question",
        )
    except HTTPException:
        raise
    except Exception as exc:
        raise format_supabase_error(exc, "saving messages") from exc

    return {
        "chat_id": chat_id,
        "title": title,
        "input_mode": req.input_mode,
        "lang": reply["lang"],
        "answer": reply["answer"],
        "speech": reply["speech"],
        "diagram_svg": safe_diagram_svg,
        "circuit_netlist": circuit_netlist,
        "circuit_title": circuit_title,
        "mermaid_code": mermaid_code,
        "image_url": image_url,
        "image_error": image_error,
        "photo_meta": photo_meta,
        "used_search": used_search,
        "sources": sources,
        "search_note": search_note,
    }


@app.post("/api/speak")
async def speak(
    req: SpeakRequest,
    _user: AuthenticatedUser = Depends(require_rate_limited_user),
):
    clean_text = clean_spoken_text(req.text)
    if not clean_text:
        raise HTTPException(status_code=400, detail="Text for speech cannot be empty.")

    if req.lang == "english":
        voice = ENGLISH_VOICE
    else:
        voice = TAMIL_VOICES.get(req.ta_voice, TAMIL_VOICES["pallavi"])

    buf = io.BytesIO()
    try:
        communicate = edge_tts.Communicate(clean_text, voice)
        async for chunk in communicate.stream():
            if chunk.get("type") == "audio":
                buf.write(chunk["data"])
    except Exception as exc:
        raise HTTPException(
            status_code=502,
            detail=f"Voice generation failed: {redact_secrets(str(exc))}",
        ) from exc

    audio_data = buf.getvalue()
    if not audio_data:
        raise HTTPException(status_code=502, detail="Voice generator returned no audio.")

    return Response(
        content=audio_data,
        media_type="audio/mpeg",
        headers={"Cache-Control": "no-store"},
    )


if __name__ == "__main__":
    import uvicorn

    port = int(os.getenv("PORT", str(SERVER_PORT)))
    uvicorn.run(app, host="127.0.0.1", port=port)
