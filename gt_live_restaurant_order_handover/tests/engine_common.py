from uuid import uuid4

from odoo import Command

from ..models.ownership import EVENT, MANAGER, REQUEST
from .common import HandoverCommon


class EngineCommon(HandoverCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        for user in (cls.manager, cls.remote):
            user.sudo().write({"group_ids": [Command.link(cls.env.ref(MANAGER).id)]})
        cls.bkey = cls.second._register_device(cls.cafe.id)
        cls.mkey = cls.devices.with_user(cls.manager)._register_device(cls.cafe.id)
        cls.keys = {cls.alice.id: cls.key, cls.bob.id: cls.bkey, cls.manager.id: cls.mkey}
        cls.domain = [("order_id", "=", cls.order.id)]
        cls.events = cls.env[EVENT].with_user(cls.manager)
        cls.requests = cls.env[REQUEST].with_user(cls.manager)

    def run_op(self, user, action, rev, key=None, **kw):
        return self.order.with_user(user)._gt_operate(
            *self.keys[user.id], action, rev, key or str(uuid4()), **kw,
        )

    def claim(self):
        return self.run_op(self.alice, "claim", 0)

    def pending(self):
        self.claim()
        return self.run_op(self.alice, "request", 1, target=self.bkey[0])["request_uuid"]
