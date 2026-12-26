from unittest.mock import patch
from uuid import uuid4

from odoo.exceptions import AccessError, ValidationError
from odoo.tests import tagged

from ..models.ownership import OPERATION
from .engine_common import EngineCommon


@tagged("post_install", "-at_install")
class TestOwnership(EngineCommon):
    def test_claim_01_03_05_31(self):
        op = str(uuid4())
        outcome = self.run_op(self.alice, "claim", 0, op)
        self.assertEqual(outcome["revision"], 1)
        self.assertEqual(self.run_op(self.alice, "claim", 0, op), outcome)
        self.assertEqual(self.run_op(self.alice, "claim", 1), outcome)
        self.assertEqual(self.order.gt_owner_device_id, self.device)
        self.assertTrue(self.order.gt_assigned_at)
        with self.assertRaisesRegex(ValidationError, "already claimed"):
            self.run_op(self.manager, "claim", 1, reason="Recovery")
        self.assertEqual(self.events.search_count(self.domain), 1)

    def test_request_06_07_13_23(self):
        self.claim()
        peers = self.order._gt_receivers(*self.key)
        self.assertEqual({p["identifier"] for p in peers}, {self.bkey[0], self.mkey[0]})
        self.assertTrue(all(set(p) == {"name", "identifier"} for p in peers))
        key = str(uuid4())
        for _ in range(2):
            self.assertEqual(self.run_op(self.alice, "request", 1, key, target=self.bkey[0]),
                             {"revision": 2, "request_uuid": key})
        req = self.requests.search(self.domain)
        self.assertEqual((req.base_revision, req.pending_revision), (1, 2))
        self.assertEqual(self.order.gt_owner_user_id, self.alice)
        with self.assertRaises(ValidationError):
            self.order._gt_authorize_edit(*self.key, 2)
        with self.assertRaises(ValidationError):
            self.run_op(self.alice, "request", 2, target=self.mkey[0])
        self.assertEqual(self.requests.search_count(self.domain), 1)

    def snapshot(self):
        order = self.order
        return (order.read(["uuid", "user_id", "session_id", "table_id", "partner_id",
                            "amount_paid", "amount_total", "amount_tax", "payment_ids",
                            "state", "account_move", "course_ids", "prep_order_ids"]),
                order.lines.read(["product_id", "uuid", "qty", "price_unit", "discount",
                                  "tax_ids", "price_subtotal", "price_subtotal_incl"]))

    def test_accept_14_15_16_17_18_26_41(self):
        before = self.snapshot()
        ref = self.pending()
        with self.assertRaises(AccessError):
            self.run_op(self.manager, "accept", 2, request=ref)
        key = str(uuid4())
        for _ in range(2):
            self.assertEqual(self.run_op(self.bob, "accept", 2, key, request=ref)["revision"], 3)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.requests.search(self.domain).state, "accepted")
        self.assertEqual(self.order.gt_owner_user_id, self.bob)
        self.order.with_user(self.bob)._gt_authorize_edit(*self.bkey, 3)
        with self.assertRaises(AccessError):
            self.order._gt_authorize_edit(*self.key, 3)
        events = self.events.search(self.domain, order="id")
        self.assertEqual(events.mapped("event_type"), [
            "ownership_assigned", "handover_requested", "handover_accepted"])
        self.assertEqual(events.mapped("resulting_revision"), [1, 2, 3])
        self.assertEqual(events[-1].previous_owner_user_id, self.alice)
        self.assertEqual(events[-1].new_owner_user_id, self.bob)

    def test_reject_19_20(self):
        ref = self.pending()
        key = str(uuid4())
        for _ in range(2):
            self.run_op(self.bob, "reject", 2, key, request=ref, reason="Busy")
        self.order._gt_authorize_edit(*self.key, 3)
        req = self.requests.search(self.domain)
        self.assertEqual((req.state, req.resolution_reason, req.resolved_by), ("rejected", "Busy", self.bob))
        self.assertEqual(self.events.search_count(self.domain), 3)

    def test_cancel_21_22_30(self):
        ref = self.pending()
        with self.assertRaises(AccessError):
            self.run_op(self.bob, "cancel", 2, request=ref)
        self.order._gt_store({"gt_revision": 3})
        with self.assertRaisesRegex(ValidationError, "Stale request"):
            self.run_op(self.bob, "accept", 3, request=ref)
        self.run_op(self.alice, "cancel", 3, request=ref)
        self.order._gt_authorize_edit(*self.key, 4)
        self.assertEqual(self.requests.search(self.domain).state, "cancelled")

    def test_takeover_33_34_35_36_37(self):
        self.pending()
        self.device.with_user(self.manager)._revoke()
        with self.assertRaises(AccessError):
            self.order._gt_authorize_edit(*self.key, 2)
        with self.assertRaises(AccessError):
            self.run_op(self.bob, "takeover", 2, target=self.bkey[0], reason="Shift")
        with self.assertRaises(ValidationError):
            self.run_op(self.manager, "takeover", 2, target=self.bkey[0], reason="  ")
        self.run_op(self.manager, "takeover", 2, target=self.bkey[0], reason="Shift")
        self.assertEqual(self.requests.search(self.domain).state, "cancelled")
        self.order.with_user(self.bob)._gt_authorize_edit(*self.bkey, 3)
        self.assertEqual(self.events.search(self.domain + [("resulting_revision", "=", 3)]).mapped("event_type"),
                         ["manager_takeover", "handover_cancelled"])

    def test_rollback_47(self):
        self.claim()
        model = type(self.events)
        record = model._record

        def fail(*args, **kwargs):
            record(*args, **kwargs)
            raise RuntimeError("Injected")

        with patch.object(model, "_record", fail):
            with self.assertRaisesRegex(RuntimeError, "Injected"):
                self.run_op(self.alice, "request", 1, target=self.bkey[0])
        self.env.invalidate_all()
        self.assertFalse(self.requests.search(self.domain))
        self.assertEqual(self.events.search_count(self.domain), 1)
        self.assertEqual(self.env[OPERATION].sudo().search_count(self.domain), 1)
        self.order._gt_authorize_edit(*self.key, 1)

    def test_changed_draft_requires_cancellation(self):
        ref = self.pending()
        self.order.lines.write({"qty": 2})
        with self.assertRaisesRegex(ValidationError, "Stale request"):
            self.run_op(self.bob, "accept", 2, request=ref)
        self.run_op(self.alice, "cancel", 2, request=ref)
        self.order._gt_authorize_edit(*self.key, 3)

    def test_recovery_without_pending(self):
        self.claim()
        self.run_op(self.manager, "takeover", 1, target=self.bkey[0], reason="Shift end")
        self.order.with_user(self.bob)._gt_authorize_edit(*self.bkey, 2)
        self.assertEqual(self.events.search(self.domain, limit=1).reason, "Shift end")

    def test_retention_after_native_delete(self):
        self.pending()
        uuid = self.order.uuid
        self.order.unlink()
        history = self.events.search([("order_uuid", "=", uuid)])
        self.assertEqual(len(history), 4)
        self.assertFalse(history.order_id)
        self.assertEqual(history[0].event_type, "ownership_closed")
        self.assertEqual(history[0].request_id.state, "cancelled")
