import json
import uuid

from app.services.deal_service import _STATUS_NOTICE
from app.services.notification_service import notify


class FakeSession:
    def __init__(self):
        self.added = []
        self.info = {}

    def add(self, obj):
        self.added.append(obj)


def test_every_settable_deal_status_has_a_notice():
    # update_deal_status can leave a deal in any of these; a missing key would 500 the status change
    for status in ("ready_for_pickup", "picked_up", "cancelled", "completed", "completed_by_farmer", "completed_by_buyer"):
        title, body = _STATUS_NOTICE[status]
        assert title and body


def test_notify_queues_json_safe_data_on_the_session():
    db, uid, deal_id = FakeSession(), uuid.uuid4(), uuid.uuid4()
    notify(db, uid, "deal_confirmed", "Deal confirmed", "body", {"deal_id": deal_id})
    (n,) = db.added
    assert n.user_id == uid and n.type == "deal_confirmed"
    assert n.data_json == {"deal_id": str(deal_id)}
    json.dumps(n.data_json)  # JSONB can't store a raw UUID
    # the matching push is queued for get_db to send after commit, tagged with the notification type
    assert db.info["pending_push"] == [(uid, "Deal confirmed", "body", {"deal_id": str(deal_id), "type": "deal_confirmed"})]
