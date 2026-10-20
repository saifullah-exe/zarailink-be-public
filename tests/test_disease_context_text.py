"""Tests for the context-text service. No network: Groq is replaced by a fake.
The request bodies in fixtures/ are written by the Flutter app's own test
(test/disease_context_test.dart), so this is also a contract test.

Run:  python -m pytest tests  (from backend_disease_context/, or from the backend repo root)
"""
import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.schemas.disease_context import ContextTextRequest
from app.services.disease_context_text import build_context_text, validate_reply

SAMPLES = json.loads((Path(__file__).parent / "fixtures" / "sample_context_requests.json").read_text(encoding="utf-8"))


def req(kind: str) -> ContextTextRequest:
    return ContextTextRequest.model_validate(SAMPLES[kind])


class FakeGroq:
    """Mimics groq.AsyncGroq().chat.completions.create(...)."""

    def __init__(self, reply=None, delay=0.0, error=None):
        self.reply, self.delay, self.error = reply, delay, error
        self.calls = []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    async def _create(self, **kw):
        self.calls.append(kw)
        if self.delay:
            await asyncio.sleep(self.delay)
        if self.error:
            raise self.error
        content = self.reply if isinstance(self.reply, str) else json.dumps(self.reply, ensure_ascii=False)
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=content))])


def rewrite(r: ContextTextRequest, **override):
    """A well-behaved LLM reply: same fields as the templates, reworded."""
    out = {}
    for lang in ("en", "ur"):
        t = r.templates[lang].model_dump()
        out[lang] = {k: (None if v is None else f"[{lang}] {v}") for k, v in t.items()}
    for path, value in override.items():
        lang, field = path.split("__")
        out[lang][field] = value
    return out


@pytest.mark.parametrize("kind", ["disease", "unsure", "healthy"])
def test_app_samples_parse(kind):
    r = req(kind)
    assert set(r.templates) == {"en", "ur"}
    assert r.templates["en"].weather_summary


def test_good_reply_is_used():
    r = req("disease")
    fake = FakeGroq(rewrite(r))
    res = asyncio.run(build_context_text(r, client=fake))
    assert res.source == "llm"
    assert res.en.fit_text.startswith("[en] ")
    assert res.ur.weather_summary.startswith("[ur] ")
    # the LLM only saw the finished facts, never raw hourly weather
    sent = json.loads(fake.calls[0]["messages"][1]["content"])
    assert set(sent) == {"crop", "is_unsure", "is_healthy", "diagnosis_name", "weather_fit", "spray", "weather", "templates"}


def test_reply_naming_another_disease_falls_back_to_templates():
    r = req("disease")  # potato Late_Blight -> "Early blight" is forbidden
    bad = rewrite(r, en__fit_text="This could also be Early blight.")
    res = asyncio.run(build_context_text(r, client=FakeGroq(bad)))
    assert res.source == "template"
    assert res.en == r.templates["en"]


def test_reply_cannot_add_a_line_the_template_did_not_have():
    r = req("healthy")  # healthy: no fit_text / spray_text in the templates
    reply = rewrite(r, en__spray_text="Spray copper now.", ur__fit_text="کچھ")
    res = asyncio.run(build_context_text(r, client=FakeGroq(reply)))
    assert res.en.spray_text is None
    assert res.ur.fit_text is None


def test_not_json_timeout_and_error_fall_back():
    r = req("unsure")
    for fake in (FakeGroq("not json"), FakeGroq(rewrite(r), delay=10), FakeGroq(error=RuntimeError("down"))):
        res = asyncio.run(build_context_text(r, client=fake)) if fake.delay == 0 else _with_short_timeout(r, fake)
        assert res.source == "template"
        assert res.ur == r.templates["ur"]


def _with_short_timeout(r, fake):
    import app.services.disease_context_text as svc

    old = svc.LLM_TIMEOUT_S
    svc.LLM_TIMEOUT_S = 0.05
    try:
        return asyncio.run(build_context_text(r, client=fake))
    finally:
        svc.LLM_TIMEOUT_S = old


def test_missing_field_keeps_template_line():
    r = req("disease")
    reply = rewrite(r)
    del reply["en"]["spray_text"]
    res = asyncio.run(build_context_text(r, client=FakeGroq(reply)))
    assert res.source == "llm"
    assert res.en.spray_text == r.templates["en"].spray_text


def test_cache_hit_skips_groq():
    r = req("disease")

    class MemCache:
        def __init__(self):
            self.d = {}

        async def get(self, k):
            return self.d.get(k)

        async def set(self, k, v, ex):
            self.d[k] = v

    cache, fake = MemCache(), FakeGroq(rewrite(r))
    first = asyncio.run(build_context_text(r, client=fake, cache=cache))
    second = asyncio.run(build_context_text(r, client=fake, cache=cache))
    assert first == second and len(fake.calls) == 1


def test_validate_reply_rejects_non_dict():
    assert validate_reply("[1,2]", req("disease")) is None
    assert validate_reply(None, req("disease")) is None


def test_templates_need_both_languages():
    from pydantic import ValidationError

    body = dict(SAMPLES["disease"])
    body["templates"] = {"en": body["templates"]["en"]}
    with pytest.raises(ValidationError):  # -> 422 at the route, not a 500 from the service
        ContextTextRequest.model_validate(body)


def test_cache_key_depends_on_forbidden_names():
    from app.services.disease_context_text import _cache_key

    a = req("disease")
    b = a.model_copy(update={"forbidden_names": {"en": ["Something else"], "ur": []}})
    assert _cache_key(a) != _cache_key(b)


def test_no_api_key_falls_back_without_calling_groq(monkeypatch):
    import app.services.disease_context_text as svc

    monkeypatch.setattr(svc, "get_settings", lambda: SimpleNamespace(groq_api_key=None))
    res = asyncio.run(build_context_text(req("disease")))
    assert res.source == "template"


def test_groq_call_settings():
    """gpt-oss needs room for its reasoning tokens and low reasoning effort to stay inside 6 s."""
    r = req("disease")
    fake = FakeGroq(reply=rewrite(r))
    asyncio.run(build_context_text(r, client=fake))
    kw = fake.calls[0]
    assert kw["max_tokens"] >= 2000
    assert kw["extra_body"] == {"reasoning_effort": "low"}
    assert kw["response_format"] == {"type": "json_object"}

