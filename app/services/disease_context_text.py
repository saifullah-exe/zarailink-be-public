"""LLM wording for the disease-scan weather card.

Input: the phone's finished facts + template texts (schemas/disease_context.py).
Output: the same facts, rewritten by the LLM in simple English and Urdu.

Safety (also checked again on the phone):
  * the LLM gets only the finished JSON (no raw weather rows);
  * a reply that names a disease from `forbidden_names`, adds a line the
    template did not have, or is not valid JSON is thrown away -> templates;
  * Groq errors / timeouts -> templates. The farmer always gets an answer.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
from typing import Any, Optional, Protocol

from app.core.config import get_settings
from app.schemas.disease_context import ContextTextRequest, ContextTextResponse, Texts

log = logging.getLogger(__name__)

GROQ_MODEL = get_settings().groq_model  # check the live model id in the Groq console
LLM_TIMEOUT_S = 6.0
CACHE_TTL_S = 3 * 3600
FIELDS = ("weather_summary", "fit_text", "risk_text", "spray_text")

SYSTEM_PROMPT = """You rewrite short advice for a Pakistani farmer about a crop disease scan.
You get JSON with the scan result, weather numbers, rule verdicts, spray advice and TEMPLATE texts in English ("en") and Urdu ("ur").
Rewrite each template text so it is clear and natural for a farmer, in simple words.
Rules:
- Keep every fact and number from the template. Do not add facts, numbers, chemicals, doses or advice that are not in the input.
- Never add, change or rename a disease or pest. Mention only names that already appear in that template text.
- If a template field is null, return null for it.
- If is_unsure is true, do not name any disease as the diagnosis.
- "ur" must be simple Urdu in Urdu script; "en" simple English. Max 2 short sentences per field.
Return only JSON: {"en": {"weather_summary": "...", "fit_text": ..., "risk_text": ..., "spray_text": ...}, "ur": {...same keys...}}"""


class ChatClient(Protocol):
    """The part of groq.AsyncGroq that we use (lets tests pass a fake)."""

    chat: Any


class Cache(Protocol):
    async def get(self, key: str) -> Optional[str]: ...
    async def set(self, key: str, value: str, ex: int) -> Any: ...


def _llm_input(req: ContextTextRequest) -> dict[str, Any]:
    return {
        "crop": req.crop,
        "is_unsure": req.is_unsure,
        "is_healthy": req.is_healthy,
        "diagnosis_name": req.diagnosis_name.model_dump() if req.diagnosis_name else None,
        "weather_fit": req.verdict.fit if req.verdict else None,
        "spray": req.spray.model_dump() if req.spray else None,
        "weather": req.weather,
        "templates": {k: v.model_dump() for k, v in req.templates.items()},
    }


def validate_reply(raw: Optional[str], req: ContextTextRequest) -> Optional[dict[str, Texts]]:
    """Returns the per-language texts if the reply is safe to show, else None."""
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        log.warning("context-text: LLM reply is not JSON: %.200r", raw)
        return None
    if not isinstance(data, dict):
        log.warning("context-text: LLM reply is not a JSON object: %.200r", raw)
        return None
    out: dict[str, Texts] = {}
    for lang in ("en", "ur"):
        tpl = req.templates.get(lang)
        got = data.get(lang)
        if tpl is None or not isinstance(got, dict):
            log.warning("context-text: LLM reply has no %r object: %.200r", lang, raw)
            return None
        fields: dict[str, Optional[str]] = {}
        for f in FIELDS:
            want = getattr(tpl, f)
            val = got.get(f)
            if want is None:
                fields[f] = None  # never add a line the template did not have
                continue
            if not isinstance(val, str) or not val.strip() or len(val) > 600:
                fields[f] = want  # missing / bad field: keep the template line
                continue
            fields[f] = val.strip()
        text = " ".join(v for v in fields.values() if v).lower()
        for name in req.forbidden_names.get(lang, []):
            if name and name.lower() in text:
                log.warning("context-text: LLM named a forbidden disease %r (%s)", name, lang)
                return None
        out[lang] = Texts(**fields)
    return out


def _cache_key(req: ContextTextRequest) -> str:
    # forbidden_names is not sent to the LLM but decides whether a reply is safe,
    # so a reply checked against one list must not be served for another
    blob = json.dumps({**_llm_input(req), "forbidden_names": req.forbidden_names}, sort_keys=True, ensure_ascii=False)
    return "ctxtext:" + hashlib.sha1(blob.encode("utf-8")).hexdigest()


def _templates(req: ContextTextRequest) -> ContextTextResponse:
    return ContextTextResponse(en=req.templates["en"], ur=req.templates["ur"], source="template")


async def build_context_text(
    req: ContextTextRequest,
    client: Optional[ChatClient] = None,
    cache: Optional[Cache] = None,
) -> ContextTextResponse:
    if "en" not in req.templates or "ur" not in req.templates:
        raise ValueError("templates must contain 'en' and 'ur'")

    key = _cache_key(req)
    if cache is not None:
        try:
            hit = await cache.get(key)
            if hit:
                return ContextTextResponse.model_validate_json(hit)
        except Exception:  # cache problems must never break the endpoint
            log.exception("context-text: cache read failed")

    own_client = client is None
    if own_client:
        if not get_settings().groq_api_key:
            log.warning("context-text: GROQ_API_KEY not set, using templates")
            return _templates(req)
        try:
            from groq import AsyncGroq  # imported lazily so tests do not need it

            # max_retries=0: a 429 (free-plan limit) goes straight to templates instead of
            # burning the 6 s budget on the SDK's default 2 retries
            client = AsyncGroq(api_key=get_settings().groq_api_key, max_retries=0)
        except Exception:
            log.exception("context-text: no Groq client")
            return _templates(req)

    try:
        resp = await asyncio.wait_for(
            client.chat.completions.create(
                model=GROQ_MODEL,
                messages=[
                    {"role": "system", "content": SYSTEM_PROMPT},
                    {"role": "user", "content": json.dumps(_llm_input(req), ensure_ascii=False)},
                ],
                temperature=0.2,
                max_tokens=2000,  # gpt-oss reasoning tokens count toward this; 700 cut the 8 EN/UR texts off
                response_format={"type": "json_object"},
                extra_body={"reasoning_effort": "low"},  # via extra_body so any groq SDK version passes it
            ),
            timeout=LLM_TIMEOUT_S,
        )
        raw = resp.choices[0].message.content
    except asyncio.TimeoutError:
        log.warning("context-text: Groq call timed out after %.1f s", LLM_TIMEOUT_S)
        return _templates(req)
    except Exception:
        log.exception("context-text: Groq call failed")
        return _templates(req)
    finally:
        if own_client:  # one client per request: close its connection pool so warm instances don't leak sockets
            try:
                await client.close()
            except Exception:
                log.exception("context-text: closing Groq client failed")

    texts = validate_reply(raw, req)
    if texts is None:
        return _templates(req)

    result = ContextTextResponse(en=texts["en"], ur=texts["ur"], source="llm", model=GROQ_MODEL)
    if cache is not None:
        try:
            await cache.set(key, result.model_dump_json(), ex=CACHE_TTL_S)
        except Exception:
            log.exception("context-text: cache write failed")
    return result
