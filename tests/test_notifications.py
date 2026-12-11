import asyncio
import json
import re
import uuid
from types import SimpleNamespace

from app.models.user import User
from app.services import notice_text
from app.services.notification_service import notify, notify_t
from app.services.zarai_agent_text import LANGS


class FakeSession:
    def __init__(self):
        self.added = []
        self.info = {}

    def add(self, obj):
        self.added.append(obj)

    async def get(self, model, id_):
        return getattr(self, "users", {}).get(id_) if model is User else None


def test_every_settable_deal_status_has_a_notice():
    # update_deal_status can leave a deal in any of these; a missing key would 500 the status change
    for status in ("ready_for_pickup", "picked_up", "cancelled", "completed", "completed_by_farmer", "completed_by_buyer"):
        for part in ("_title", "_body"):
            assert all(notice_text.T[f"ds_{status}{part}"][lang] for lang in LANGS)


def test_notice_texts_complete_and_placeholders_match():
    keys = {k.rsplit("_", 1)[0] for k in notice_text.T}
    for k in keys:
        assert f"{k}_title" in notice_text.T and f"{k}_body" in notice_text.T
    for k, d in notice_text.T.items():
        want = set(re.findall(r"{(\w+)}", d["en"]))
        for lang in LANGS:
            assert d[lang] and set(re.findall(r"{(\w+)}", d[lang])) == want, (k, lang)


def test_notify_t_uses_the_readers_language():
    db, uid = FakeSession(), uuid.uuid4()
    db.users = {uid: SimpleNamespace(preferred_language="pa")}
    asyncio.run(notify_t(db, uid, "offer_accepted", "offer_accepted", {"offer_id": "o1"}, p=2900.0, q=50))
    (n,) = db.added
    assert n.title == notice_text.T["offer_accepted_title"]["pa"] and "2900" in n.body and "2900.0" not in n.body
    assert n.data_json == {"offer_id": "o1", "lang": "pa"}
    # the push is English then Urdu whatever the reader's language, with the four texts in data
    _, title, body, data = db.info["pending_push"][0]
    assert title == "Your offer was accepted · آپ کی آفر منظور ہو گئی"
    assert body.startswith("Rs. 2900/maund for 50 maund.") and chr(10) * 2 + "50 من، 2900 روپے" in body
    assert data["title_en"] == "Your offer was accepted" and data["body_ur"].startswith("50 من") and data["lang"] == "pa"
    # unknown user / language -> Urdu; crop names are translated
    asyncio.run(notify_t(db, uuid.uuid4(), "negotiation_started", "negotiation_started", crop="Wheat"))
    assert "گندم" in db.added[-1].body and db.added[-1].data_json["lang"] == "ur"


def test_notify_queues_json_safe_data_on_the_session():
    db, uid, deal_id = FakeSession(), uuid.uuid4(), uuid.uuid4()
    notify(db, uid, "deal_confirmed", "Deal confirmed", "body", {"deal_id": deal_id})
    (n,) = db.added
    assert n.user_id == uid and n.type == "deal_confirmed"
    assert n.data_json == {"deal_id": str(deal_id)}
    json.dumps(n.data_json)  # JSONB can't store a raw UUID
    # the matching push is queued for get_db to send after commit, tagged with the notification type
    assert db.info["pending_push"] == [(uid, "Deal confirmed", "body", {"deal_id": str(deal_id), "type": "deal_confirmed"})]
