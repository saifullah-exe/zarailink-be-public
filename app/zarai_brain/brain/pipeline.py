"""One question in, one checked answer out.

  question + app context
      -> normalise, find crops / topics (Urdu, Punjabi, Roman Urdu)
      -> hybrid retrieval over the knowledge base, weighted to the farmer's crop
      -> self-hosted LLM, JSON answer          (skipped if LLM_ENABLED=0)
      -> guard: language, length, actions, banned pesticides, doses
      -> on any failure: a grounded answer built from the context and the
         best passage (never an invented one)
"""

from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass

from .config import Settings
from .guard import check, sentences
from .knowledge import Passage, load_all
from .llm import ChatModel, LLMError, OpenAICompatible, extract_json
from .prompts import build_messages, key_facts
from .retriever import Hit, Retriever
from .schemas import Action, ChatReply, ChatRequest
from .text import CROP_WORDS, TOPIC_WORDS, crops_in, is_small_talk, is_task_question, script_share, topics_in

log = logging.getLogger("zarai_brain")

# Best BM25 score below which a question with no crop and no topic is "not in the knowledge base".
# Measured 2026-11-28: strawberries / saffron 5.7, cricket 6.1, Urdu strawberry 0; real questions 14-25.
OFF_TOPIC_BM25 = 7.0

# app crop names (as the phone sends them) -> knowledge keys
APP_CROPS = {
    "wheat": "wheat", "rice": "rice", "cotton": "cotton", "sugarcane": "sugarcane", "maize": "maize",
    "corn": "maize", "potato": "potato", "tomato": "tomato", "chilli": "chilli", "onion": "onion",
    "gram": "gram", "chickpea": "gram", "mustard": "mustard", "canola": "mustard", "mango": "mango",
    "banana": "banana", "apple": "apple",
}
CROP_LABEL = {
    "wheat": "Wheat", "rice": "Rice", "cotton": "Cotton", "sugarcane": "Sugarcane", "maize": "Maize",
    "potato": "Potato", "tomato": "Tomato", "chilli": "Chilli", "onion": "Onion", "gram": "Gram",
    "mustard": "Mustard", "mango": "Mango", "banana": "Banana", "apple": "Apple",
}

T = {
    "greet": {"ur": "وعلیکم السلام! میں زرعی دوست ہوں۔ اپنی فصل، پانی، کھاد، بیماری، موسم یا منڈی کے بارے میں پوچھیں۔",
              "en": "Wa alaikum assalam! I am ZaraiDost. Ask me about your crop, water, fertiliser, disease, weather or mandi prices."},
    "thanks": {"ur": "خوشی ہوئی! کوئی اور سوال ہو تو پوچھیں۔", "en": "Happy to help! Ask anything else."},
    "unsure": {"ur": "اس بارے میں میرے پاس پکی معلومات نہیں۔ اپنے زرعی افسر یا ہیلپ لائن 0800-17000 سے رابطہ کریں۔",
               "en": "I don't have reliable information on this. Please contact your agriculture officer or the helpline 0800-17000."},
    "irr": {"ur": "آپ کی {crop} کا اگلا پانی: {name}، {date}۔", "en": "Next water for your {crop}: {name}, on {date}."},
    "task": {"ur": "{crop}: {step} {date} ({state})۔", "en": "{crop}: {step} on {date} ({state})."},
    "task_harvest": {"ur": "{crop}: کٹائی کا وقت شروع ہو گیا ہے ({window})۔", "en": "{crop}: the harvest window is open ({window})."},
    "state": {"ur": {"due": "ابھی کرنا ہے", "overdue": "دیر ہو چکی، جلد کریں", "postponed": "بارش کی وجہ سے ابھی نہیں",
                     "upcoming": "آنے والا"},
              "en": {"due": "due now", "overdue": "overdue, do it soon", "postponed": "held back for rain",
                     "upcoming": "coming up"}},
    "irr_noname": {"ur": "آپ کی {crop} کا اگلا پانی {date} کو ہے۔", "en": "Next water for your {crop} is on {date}."},
    "fert_noname": {"ur": "{date} کو کھاد ڈالنے کا وقت ہے، تفصیل فصل کے ڈیش بورڈ میں دیکھیں۔",
                    "en": "Fertiliser is due on {date}; see the crop dashboard for details."},
    "stage_noname": {"ur": "آپ کی {crop} بوائی کے {n} دن بعد کی ہے۔", "en": "Your {crop} is {n} days after sowing."},
    "irr_postponed": {"ur": "بارش کی وجہ سے ابھی پانی نہ لگائیں، زمین کی نمی دیکھ کر لگائیں۔",
                      "en": "Hold the water for now because of rain; water when the soil needs it."},
    "irr_overdue": {"ur": "اس میں تاخیر ہو چکی ہے، جلد پانی لگائیں۔", "en": "It is overdue: water soon."},
    "fert": {"ur": "آپ کی {crop} کے لیے یہ کھاد بنتی ہے:", "en": "Fertiliser due for your {crop}:"},
    "stage": {"ur": "آپ کی {crop} اس وقت {stage} کے مرحلے میں ہے (دن {n})۔", "en": "Your {crop} is at the {stage} stage (day {n})."},
    "rain_soon": {"ur": "اگلے 24 گھنٹے میں {mm} ملی میٹر بارش متوقع ہے: آج پانی اور سپرے نہ کریں۔",
                  "en": "{mm} mm rain is expected in the next 24 hours: do not irrigate or spray today."},
    "off_topic": {"ur": "میں صرف کھیتی باڑی اور زرعی لنک ایپ کے بارے میں مدد کرتا ہوں، اور اس بارے میں میرے پاس پکی معلومات نہیں۔ "
                        "کسی اور فصل کے لیے اپنے زرعی افسر یا ہیلپ لائن 0800-17000 سے رابطہ کریں۔",
                  "en": "I only help with farming and the ZaraiLink app, and I don't have reliable information on this. "
                        "For other crops, contact your agriculture officer or the helpline 0800-17000."},
    "off_topic_fu": {"ur": ["گندم کو پانی کب لگاؤں؟", "آج منڈی کا ریٹ کیا ہے؟"],
                     "en": ["When should I water my wheat?", "What are today's mandi rates?"]},
}

TOPIC_ACTION = {
    "disease": "open_disease_scan", "pest": "open_disease_scan", "spray": "open_disease_scan",
    "sowing": "open_planting_advisor", "market": "open_market_rates", "soil": "open_soil",
}


@dataclass
class Facts:
    """What the app context says about the question: used by the fallback
    and to judge the answer's doses / crop ids."""
    lines: list[str]
    crop_ids: set[str]
    crop_names: set[str]
    focus_key: str | None
    focus_label: str | None
    focus_id: str | None
    grounding: str


def _crop_key(name: str | None) -> str | None:
    return APP_CROPS.get((name or "").strip().lower()) if name else None


class Brain:
    def __init__(self, settings: Settings, llm: ChatModel | None = None, passages: list[Passage] | None = None):
        self.s = settings
        self.llm: ChatModel | None = llm
        if self.llm is None and settings.llm_enabled:
            self.llm = OpenAICompatible(settings.llm_base_url, settings.llm_model, settings.llm_api_key,
                                        settings.llm_temperature, settings.llm_max_tokens, settings.llm_timeout_s)
        self._passages_override = passages
        self.reindex()

    def reindex(self) -> int:
        ps = self._passages_override or load_all(self.s.knowledge_dir, self.s.calendar_path, self.s.disease_rules_path)
        self.passages = ps
        self.retriever = Retriever(ps, self.s.embed_model, self.s.cache_dir)
        log.info("knowledge: %d passages (%s)", len(ps), self.retriever.mode)
        return len(ps)

    # ── context ────────────────────────────────────────────────────────────

    def _facts(self, req: ChatRequest, topics: list[str], asked: list[str]) -> Facts:
        ctx = req.context or {}
        lang = req.lang
        crops = [c for c in (ctx.get("crops") or []) if isinstance(c, dict)]
        crop_ids = {str(c.get("crop_id")) for c in crops if c.get("crop_id")}
        crop_names = {str(c.get("crop", "")).lower() for c in crops if c.get("crop")}
        focus = ctx.get("focus_crop") if isinstance(ctx.get("focus_crop"), dict) else None
        if focus and focus.get("crop_id"):
            crop_ids.add(str(focus["crop_id"]))
        if req.focus_crop_id and not focus:
            focus = next((c for c in crops if c.get("crop_id") == req.focus_crop_id), None)
        if focus and asked and _crop_key(focus.get("crop")) not in asked:
            # "what about my cotton?" while the wheat is in focus
            focus = next((c for c in crops if _crop_key(c.get("crop")) in asked), None)
        focus_key = _crop_key(focus.get("crop")) if focus else (asked[0] if asked else None)
        label = (focus or {}).get("crop") or (CROP_LABEL.get(asked[0]) if asked else None)
        # the app's schedule names are English; an Urdu answer must not paste them in ("آپ کی Wheat ... Urea")
        shown = CROP_WORDS[focus_key][0] if lang == "ur" and focus_key in CROP_WORDS else label

        def own(s) -> str | None:
            s = str(s or "").strip()
            ar, la = script_share(s)
            return s if s and ((lang == "ur" and ar >= 0.6) or (lang == "en" and la >= 0.6)) else None

        lines: list[str] = []
        if focus:
            n = focus.get("next_irrigation")
            if "irrigation" in topics and isinstance(n, dict):
                name = own(n.get("name"))
                lines.append(T["irr"][lang].format(crop=shown, name=name, date=n.get("due_date")) if name
                             else T["irr_noname"][lang].format(crop=shown, date=n.get("due_date")))
                if n.get("state") == "postponed":
                    lines.append(T["irr_postponed"][lang])
                elif n.get("state") == "overdue":
                    lines.append(T["irr_overdue"][lang])
            due = [t for t in (focus.get("fertiliser_due") or []) if isinstance(t, dict)]
            if "fertilizer" in topics and due:
                lines.append(T["fert"][lang].format(crop=shown))
                for t in due:
                    text = " ".join(x for x in (own(t.get("name")), own(t.get("detail"))) if x)
                    lines.append(f"{t.get('due_date')}: {text}" if text else T["fert_noname"][lang].format(date=t.get("due_date")))
            if "stage" in topics and focus.get("stage"):
                stage = own(focus["stage"])
                lines.append(T["stage"][lang].format(crop=shown, stage=stage, n=focus.get("days_since_sowing", "")) if stage
                             else T["stage_noname"][lang].format(crop=shown, n=focus.get("days_since_sowing", "")))
                if own(focus.get("stage_tip")):
                    lines.append(own(focus.get("stage_tip")))
        if is_task_question(req.message):
            # "what should I do today?": every crop's open steps from the app's own schedule, so even the no-model
            # fallback answers it (measured: it used to quote the app guide)
            for c in crops[:6]:
                key = _crop_key(c.get("crop"))
                name = CROP_WORDS[key][0] if lang == "ur" and key in CROP_WORDS else c.get("crop")
                steps = [c.get("next_irrigation")] + list(c.get("fertiliser_due") or [])[:1]
                for s in [s for s in steps if isinstance(s, dict)]:
                    if s.get("state") in ("due", "overdue", "postponed") or (isinstance(s.get("in_days"), int) and s["in_days"] <= 1):
                        lines.append(T["task"][lang].format(crop=name, step=own(s.get("name")) or "", date=s.get("due_date"),
                                                            state=T["state"][lang].get(s.get("state"), s.get("state") or "")))
                if c.get("harvest_overdue") or c.get("harvest_due_now"):
                    lines.append(T["task_harvest"][lang].format(crop=name, window=c.get("harvest_window", "")))
        wx = ctx.get("weather") if isinstance(ctx.get("weather"), dict) else {}
        rain = wx.get("rain_next_24h_mm")
        if isinstance(rain, (int, float)) and rain > 5 and {"irrigation", "spray", "fertilizer", "weather"} & set(topics):
            lines.insert(0, T["rain_soon"][lang].format(mm=round(rain)))
        grounding = json.dumps(ctx, ensure_ascii=False, default=str)
        focus_id = str(focus["crop_id"]) if isinstance(focus, dict) and focus.get("crop_id") else None
        return Facts(lines, crop_ids, crop_names, focus_key, label, focus_id, grounding)

    # ── answers ────────────────────────────────────────────────────────────

    def _rules_reply(self, req: ChatRequest) -> ChatReply | None:
        if not is_small_talk(req.message):
            return None
        thanks = any(w in req.message.lower() for w in ("شکریہ", "thank", "shukriya", "جزاک"))
        return ChatReply(
            answer=T["thanks" if thanks else "greet"][req.lang],
            follow_ups=[] if thanks else (
                ["میری فصل کو پانی کب لگانا ہے؟", "اس ہفتے موسم کیسا رہے گا؟"] if req.lang == "ur"
                else ["When should I water my crop?", "How is the weather this week?"]),
            source="rules", lang=req.lang, confidence="high",
        )

    def _passage_text(self, p: Passage, lang: str) -> list[str]:
        own = p.meta.get(lang) if isinstance(p.meta, dict) else None
        text = own or p.text
        out = []
        for line in text.splitlines():
            for s in sentences(line.strip().lstrip("-•* ")):
                ar, la = script_share(s)
                if (lang == "ur" and ar >= 0.6) or (lang == "en" and la >= 0.6):
                    out.append(s)
        return out

    def _fallback(self, req: ChatRequest, hits: list[Hit], facts: Facts, topics: list[str],
                  flags: list[str]) -> ChatReply:
        lang = req.lang
        lines = list(facts.lines)
        used: list[Hit] = []
        if lines and is_task_question(req.message):
            hits = []  # the farmer's own schedule answers "what to do"; a passage would only add noise
        for h in hits[:2]:
            ss = self._passage_text(h.passage, lang)
            if ss:
                used.append(h)
                lines += ss[: 4 if not lines else 2]
        if not lines:
            return ChatReply(answer=T["unsure"][lang], source="retrieval", lang=lang, confidence="low",
                             actions=[{"type": "open_common_questions"}], flags=flags + ["no_grounding"])
        answer = " ".join(lines[:2])
        actions = []
        schedule_q = bool({"irrigation", "fertilizer", "stage", "harvest"} & set(topics))
        if facts.focus_id and schedule_q:
            actions.append({"type": "open_crop_dashboard", "crop": facts.focus_label, "crop_id": facts.focus_id})
        elif schedule_q and not facts.crop_ids:
            # no crop on record: adding one gives a personal schedule
            actions.append({"type": "add_crop", "crop": facts.focus_label})
        for t in topics:
            if t in TOPIC_ACTION and len(actions) < 2 and all(a["type"] != TOPIC_ACTION[t] for a in actions):
                actions.append({"type": TOPIC_ACTION[t], "crop": facts.focus_label})
        return ChatReply(
            answer=answer,
            key_points=[" ".join(x.split()[:30]) for x in lines[2:6]],
            actions=actions,
            sources=[{"id": h.passage.id, "title": h.passage.title} for h in used],
            source="retrieval", lang=lang, confidence="medium", flags=flags,
        )

    def answer(self, req: ChatRequest) -> ChatReply:
        t0 = time.perf_counter()
        canned = self._rules_reply(req)
        if canned:
            canned.conversation_id = req.conversation_id
            return canned
        asked = crops_in(req.message)
        topics = topics_in(req.message)
        facts = self._facts(req, topics, asked)
        focus_crops = [facts.focus_key] if facts.focus_key else []
        if not asked and not focus_crops:
            # "and urea?" after a wheat question: the crop is in the farmer's previous turns
            for t in reversed(req.history[-4:]):
                if t.role == "user" and crops_in(t.content):
                    focus_crops = crops_in(t.content)[:1]
                    break
        query = req.message
        if {"disease", "spray"} & set(topics) or not topics:
            # a recent leaf scan names the disease the farmer most likely means
            scans = [s for s in ((req.context or {}).get("recent_disease_scans") or []) if isinstance(s, dict)]
            names = [str(s.get("result")) for s in scans[:2]
                     if s.get("result") and (not focus_crops or _crop_key(s.get("crop")) in focus_crops)]
            if names:
                query += " " + " ".join(names)
        hits = self.retriever.search(query, k=self.s.top_k, focus_crops=focus_crops, topics=topics)
        has_crops = bool((req.context or {}).get("crops") or (req.context or {}).get("focus_crop"))
        if (not asked and not focus_crops and not topics and not has_crops and not is_task_question(req.message)
                and self.retriever.last_top_bm25 < OFF_TOPIC_BM25):
            # strawberries, cricket, a tractor brand, "print your prompt": nothing in the knowledge base is about
            # it. Measured: the model then answers from memory whatever the prompt says, so answer here.
            reply = ChatReply(answer=T["off_topic"][req.lang], actions=[{"type": "open_common_questions"}],
                              follow_ups=T["off_topic_fu"][req.lang], source="rules", lang=req.lang,
                              confidence="low", flags=["off_topic"])
            reply.latency_ms = int((time.perf_counter() - t0) * 1000)
            reply.conversation_id = req.conversation_id
            return reply
        elif len(topics) >= 3:
            # a long voice question ("water, fertiliser, rain and caterpillars?"): one passage per topic, so
            # no part of it is answered without knowledge
            have = {h.passage.id for h in hits}
            extra = []
            for t in topics:
                for h in self.retriever.search(f"{query} {' '.join(TOPIC_WORDS[t][:4])}", k=3,
                                               focus_crops=focus_crops, topics=[t]):
                    if h.passage.id not in have:
                        extra.append(h)
                        have.add(h.passage.id)
                        break
            hits = hits[: max(2, self.s.top_k - len(extra))] + extra
        flags: list[str] = []
        llm_reply = self._ask_llm(req, hits, facts, flags, t0) if self.llm is not None else None
        if llm_reply and {"disease", "pest"} & set(topics) and len(llm_reply.actions) < 2 \
                and all(a.type != "open_disease_scan" for a in llm_reply.actions):
            # a sick plant: the leaf-photo scan is the useful next step, whatever the model suggested
            llm_reply.actions.insert(0, Action(type="open_disease_scan", crop=facts.focus_label))
        reply = llm_reply or self._fallback(req, hits, facts, topics, flags)
        reply.latency_ms = int((time.perf_counter() - t0) * 1000)
        reply.conversation_id = req.conversation_id
        return reply

    def _ask_llm(self, req: ChatRequest, hits: list[Hit], facts: Facts, flags: list[str], t0: float) -> ChatReply | None:
        assert self.llm is not None
        passages = [h.passage for h in hits]
        history = [t.model_dump() for t in req.history]
        msgs = build_messages(question=req.message, lang=req.lang, context=req.context, passages=passages,
                              history=history, max_words=self.s.max_answer_words)
        # what an answer may state: the app context (raw + the KEY FACTS lines the model saw) and the passages,
        # in both languages
        grounding = "\n".join([facts.grounding, key_facts(req.context or {}),
                               *(p.text for p in passages),
                               *(str(p.meta.get("ur")) for p in passages if isinstance(p.meta, dict) and p.meta.get("ur"))])
        source_ids = {p.id for p in passages}
        for attempt in range(2):
            left = self.s.llm_timeout_s - (time.perf_counter() - t0)
            if left < 3:
                flags.append("llm_timeout")
                return None
            try:
                out = self.llm.chat(msgs, json_mode=True, timeout=left)
            except LLMError as e:
                log.warning("llm failed: %s", e)
                flags.append("llm_unavailable")
                return None
            data = extract_json(out.text) or ({"answer": out.text} if out.text and "{" not in out.text else None)
            why: list[str] = [] if data else ["the reply was not one JSON object"]
            checked = check(data, lang=req.lang, grounding=grounding, crop_ids=facts.crop_ids,
                            crop_names=facts.crop_names, source_ids=source_ids,
                            max_words=self.s.max_answer_words, reasons=why) if data else None
            if checked:
                flags += checked.flags
                by_id = {p.id: p for p in passages}
                cited = [by_id[i] for i in checked.used_sources] or passages[:2]
                return ChatReply(
                    answer=checked.answer,
                    key_points=checked.key_points,
                    actions=checked.actions,
                    follow_ups=checked.follow_ups,
                    sources=[{"id": p.id, "title": p.title} for p in cited[:3]],
                    source="llm", lang=req.lang, confidence=checked.confidence, flags=flags,
                    model=out.model,
                )
            flags.append("bad_output" if attempt == 0 else "bad_output_again")
            lang_name = "Urdu script (اردو)" if req.lang == "ur" else "English"
            problem = "; ".join(why) or "it could not be used"
            msgs = msgs + [
                {"role": "assistant", "content": out.text[:1500]},
                {"role": "user", "content": f"That reply was rejected: {problem}. Reply again as ONE JSON object only, "
                                            f"answer in {lang_name}, shorter."},
            ]
        return None
