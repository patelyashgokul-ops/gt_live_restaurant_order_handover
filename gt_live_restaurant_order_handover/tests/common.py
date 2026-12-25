from uuid import uuid4

from odoo import Command
from odoo.addons.account.tests.common import AccountTestInvoicingCommon
from odoo.tests.common import new_test_user


class HandoverCommon(AccountTestInvoicingCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company_a = cls.env.company
        cls.company_b = cls.setup_other_company()["company"]

        def user(login, group="point_of_sale.group_pos_user", company=cls.company_a):
            return new_test_user(
                cls.env(su=True), login=login, groups=group,
                company_id=company.id, company_ids=[Command.set(company.ids)],
            )

        cls.alice = user("gt_alice")
        cls.bob = user("gt_bob")
        cls.manager = user("gt_manager", "point_of_sale.group_pos_manager")
        cls.outsider = user("gt_outsider", "base.group_user")
        cls.remote = user("gt_remote", "point_of_sale.group_pos_manager", cls.company_b)

        def config(name, restaurant=True, company=cls.company_a):
            model = cls.env["pos.config"].sudo().with_company(company)
            journal, methods = model._create_journal_and_payment_methods(
                cash_journal_vals={"name": name + " cash"},
            )
            pos = model.create({
                "name": name, "module_pos_restaurant": restaurant,
                "journal_id": journal.id, "payment_method_ids": methods,
            })
            pos.with_user(cls.remote if company == cls.company_b else cls.manager).open_ui()
            pos.current_session_id.set_opening_control(0, "")
            return pos

        cls.cafe = config("Cafe")
        cls.shop = config("Shop", False)
        cls.other = config("Remote", company=cls.company_b)
        cls.floor = cls.cafe.floor_ids
        cls.env["restaurant.table"].sudo().create({"floor_id": cls.floor.id, "table_number": 2})
        cls.tables = cls.floor.table_ids
        cls.session = cls.cafe.current_session_id
        cls.devices = cls.env["gt.pos.handover.device"].with_user(cls.alice)
        cls.cafe.with_user(cls.manager).gt_device_registration = True
        cls.key = cls.devices._register_device(cls.cafe.id)
        cls.device = cls.devices._authenticate_device(cls.cafe.id, *cls.key)
        cls.second = cls.devices.with_user(cls.bob)
        cls.old_key = cls.second._register_device(cls.cafe.id)
        cls.revoked = cls.second._authenticate_device(cls.cafe.id, *cls.old_key)
        cls.revoked.with_user(cls.manager)._revoke()
        cls.orders = cls.env["pos.order"].with_user(cls.alice)
        cls.order = cls.draft(cls.cafe)

    @classmethod
    def draft(cls, pos):
        payload = {
            "uuid": str(uuid4()), "state": "draft", "pos_reference": str(uuid4()),
            "session_id": pos.current_session_id.id,
            "table_id": cls.tables[0].id if pos.module_pos_restaurant else False,
            "amount_paid": 0, "amount_return": 0, "amount_total": 8, "amount_tax": 0,
            "lines": [[0, 0, {
                "uuid": str(uuid4()), "product_id": cls.product_a.id, "qty": 1,
                "price_unit": 8, "price_subtotal": 8, "price_subtotal_incl": 8,
                "tax_ids": [[6, 0, []]],
            }]],
        }
        result = cls.orders.sync_from_ui([payload])
        return cls.orders.browse(result["pos.order"][0]["id"])
