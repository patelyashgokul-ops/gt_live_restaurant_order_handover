from uuid import uuid4

from odoo.exceptions import AccessError, ValidationError
from odoo.tests import tagged

from ..models.ownership import OPERATION
from .engine_common import EngineCommon


@tagged("post_install", "-at_install")
class TestSecurity(EngineCommon):
    def test_unauthorized_02_08_09_10_11_12(self):
        with self.assertRaises(AccessError):
            self.order._gt_operate(self.key[0], "invalid", "claim", 0, str(uuid4()))
        with self.assertRaises(AccessError):
            self.run_op(self.bob, "claim", 0)
        with self.assertRaises(AccessError):
            self.draft(self.shop)._gt_operate(*self.key, "claim", 0, str(uuid4()))
        other = self.other.with_user(self.remote).with_context(allowed_company_ids=self.company_b.ids)
        other.gt_device_registration = True
        remote, _secret = self.devices.with_env(other.env)._register_device(other.id)
        self.claim()
        with self.assertRaises(AccessError):
            self.run_op(self.bob, "request", 1, target=self.mkey[0])
        for target in (remote, self.old_key[0], self.key[0]):
            with self.assertRaises(AccessError):
                self.run_op(self.alice, "request", 1, target=target)
        self.assertEqual(self.order.gt_revision, 1)

    def test_replay_27_28_29_32(self):
        key = str(uuid4())
        self.run_op(self.alice, "claim", 0, key)
        with self.assertRaises(ValidationError):
            self.run_op(self.alice, "claim", 0, key, reason="changed")
        with self.assertRaises(AccessError):
            self.run_op(self.bob, "request", 1, key, target=self.mkey[0])
        with self.assertRaises(ValidationError):
            self.run_op(self.alice, "request", 0, target=self.bkey[0])
        self.assertEqual(self.order.gt_revision, 1)
        self.assertFalse(self.requests.search([]))

    def test_revocation_38(self):
        ref = self.pending()
        self.requests.search([]).target_device_id._revoke()
        with self.assertRaises(AccessError):
            self.run_op(self.bob, "accept", 2, request=ref)
        self.run_op(self.manager, "cancel", 2, request=ref)
        self.order._gt_authorize_edit(*self.key, 3)

    def test_closed_39(self):
        ref = self.pending()
        self.session.write({"state": "closed"})
        with self.assertRaises(AccessError):
            self.run_op(self.bob, "accept", 2, request=ref)
        self.assertEqual(self.order.gt_handover_state, "closed")
        self.assertEqual(self.requests.search([]).state, "cancelled")

    def test_paid_40(self):
        ref = self.pending()
        self.order.write({"state": "paid"})
        with self.assertRaises(ValidationError):
            self.run_op(self.bob, "accept", 2, request=ref)
        self.assertEqual(self.order.gt_handover_state, "closed")
        self.assertEqual(self.requests.search([]).state, "cancelled")
        self.assertEqual(self.events.search([], limit=1).event_type, "ownership_closed")

    def test_integrity_42_43_44_45_46(self):
        self.pending()
        for model in (self.events, self.requests):
            rows = model.search([])
            self.assertTrue(rows)
            remote = rows.with_user(self.remote).with_context(allowed_company_ids=self.company_b.ids)
            self.assertFalse(remote.search([]))
            with self.assertRaises(AccessError):
                remote.read(["order_uuid"])
            with self.assertRaises(AccessError):
                rows.with_user(self.alice).read(["order_uuid"])
            for user in (self.manager, self.alice):
                with self.assertRaises(AccessError):
                    rows.with_user(user).create({})
                with self.assertRaises(AccessError):
                    rows.with_user(user).write({"state": "accepted"} if model == self.requests else {"reason": "x"})
                with self.assertRaises(AccessError):
                    rows.with_user(user).unlink()
        with self.assertRaises(AccessError):
            self.env[OPERATION].with_user(self.manager).search([])
        for field in ("gt_owner_device_id", "gt_revision", "gt_assigned_at", "gt_handover_state"):
            with self.assertRaises(AccessError):
                self.order.with_context(gt_internal=True).write({field: False})
