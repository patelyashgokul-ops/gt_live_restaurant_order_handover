from odoo.exceptions import AccessError, ValidationError
from odoo.tests import tagged

from .common import HandoverCommon


@tagged("post_install", "-at_install")
class TestFoundation(HandoverCommon):
    def test_04_defaults(self):
        self.assertFalse(self.cafe.gt_handover_protected)
        self.assertFalse(self.shop.gt_device_registration)
        self.assertFalse(self.order.gt_handover_protected)
        self.assertEqual(self.order.gt_revision, 0)

    def test_05_blocked(self):
        with self.assertRaises(ValidationError):
            self.cafe.with_user(self.manager).gt_handover_protected = True

    def test_06_retail(self):
        with self.assertRaises(ValidationError):
            self.shop.with_user(self.manager).gt_device_registration = True

    def test_07_policy(self):
        with self.assertRaises(AccessError):
            self.cafe.with_user(self.alice).gt_device_registration = False
        self.cafe.with_user(self.manager).gt_device_registration = False
        with self.assertRaises(AccessError):
            self.devices._authenticate_device(self.cafe.id, *self.key)

    def test_08_register_device(self):
        self.assertEqual(self.device.user_id, self.alice)
        self.assertEqual(self.device.session_id, self.session)
        with self.assertRaises(ValidationError):
            self.devices._register_device(self.cafe.id)
        key = self.second._register_device(self.cafe.id)
        self.assertEqual(self.second._authenticate_device(self.cafe.id, *key).user_id, self.bob)

    def test_09_denied(self):
        with self.assertRaises(AccessError):
            self.devices.with_user(self.outsider)._register_device(self.cafe.id)
        with self.assertRaises(AccessError):
            self.devices.create({"user_id": self.manager.id})
        with self.assertRaises(AccessError):
            self.device._revoke()

    def test_10_company(self):
        with self.assertRaises(AccessError):
            self.devices.with_user(self.remote).with_context(allowed_company_ids=self.company_b.ids)._register_device(self.cafe.id)

    def test_11_session(self):
        with self.assertRaises(AccessError):
            self.device.write({"session_id": self.shop.current_session_id.id})
        self.session.write({"state": "closing_control"})
        with self.assertRaises(AccessError):
            self.devices._authenticate_device(self.cafe.id, *self.key)

    def test_12_revoked(self):
        with self.assertRaises(AccessError):
            self.second._authenticate_device(self.cafe.id, *self.old_key)

    def test_13_owner(self):
        with self.assertRaises(ValidationError):
            self.order.sudo().write({"gt_owner_device_id": self.revoked.id, "gt_owner_user_id": self.bob.id})

    def test_14_revision(self):
        with self.assertRaises(ValidationError):
            self.order.gt_revision = -1

    def test_15_forgery(self):
        for field, value in (("gt_revision", 7), ("gt_owner_user_id", self.alice.id),
                             ("gt_handover_protected", True)):
            with self.assertRaises(AccessError):
                self.order.with_context(gt_internal=True).write({field: value})
        with self.assertRaises(AccessError):
            self.orders.with_context(default_gt_revision=8).create({
                "session_id": self.session.id, "amount_paid": 0, "amount_total": 0,
                "amount_return": 0, "amount_tax": 0,
            })

    def test_16_secret(self):
        with self.assertRaises(AccessError):
            self.device.read(["credential_digest"])
        self.assertNotIn("credential_digest", self.device.read()[0])
        self.assertNotEqual(self.device.sudo().credential_digest, self.key[1])
        with self.assertRaises(AccessError):
            self.devices._authenticate_device(self.cafe.id, self.key[0], self.key[0])

    def test_17_identity(self):
        with self.assertRaises(AccessError):
            self.second.with_context(uid=self.alice.id, user_id=self.alice.id)._authenticate_device(
                self.cafe.id, *self.key,
            )
        with self.assertRaises(AccessError):
            self.device.with_user(self.manager).write({"user_id": self.bob.id})
        self.assertFalse(self.second.search([("id", "=", self.device.id)]))

    def test_18_rules(self):
        remote = self.devices.with_user(self.remote).with_context(allowed_company_ids=self.company_b.ids)
        self.assertFalse(remote.search([]))
        with self.assertRaises(AccessError):
            remote.browse(self.device.id).read(["identifier"])
        self.assertIn(self.device, self.devices.with_user(self.manager).search([]))

    def test_19_native(self):
        self.order.write({"customer_count": 3})
        self.assertEqual(self.order.customer_count, 3)
        self.assertEqual(self.order.gt_handover_state, "unassigned")

    def test_20_restaurant(self):
        data = self.orders.with_user(self.bob).read_pos_data_uuid(self.order.uuid)
        self.assertEqual(data["pos.order"][0]["id"], self.order.id)
        self.assertEqual(data["pos.order.line"][0]["uuid"], self.order.lines.uuid)
        self.assertEqual(self.order.table_id, self.tables[0])

    def test_21_shop(self):
        order = self.draft(self.shop)
        self.assertFalse(order.table_id)
        self.assertEqual(order.state, "draft")
        self.assertEqual(order.amount_total, 8)
