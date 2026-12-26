from odoo import _, api, fields, models
from odoo.exceptions import AccessError, ValidationError

from .ownership import _lock


_METADATA = {
    "gt_owner_device_id", "gt_owner_user_id", "gt_revision", "gt_handover_state",
    "gt_handover_protected", "gt_assigned_at",
}


class PosOrder(models.Model):
    _inherit = "pos.order"

    gt_handover_protected = fields.Boolean(readonly=True, copy=False)
    gt_owner_device_id = fields.Many2one("gt.pos.handover.device", readonly=True, copy=False)
    gt_owner_user_id = fields.Many2one("res.users", readonly=True, copy=False)
    gt_revision = fields.Integer(default=0, required=True, readonly=True, copy=False)
    gt_assigned_at = fields.Datetime(readonly=True, copy=False)
    gt_handover_state = fields.Selection([
        ("unassigned", "Unassigned"), ("owned", "Owned"),
        ("handover_pending", "Handover pending"), ("closed", "Closed"),
    ], default="unassigned", required=True, readonly=True, copy=False)

    _gt_revision_valid = models.Constraint("CHECK (gt_revision >= 0)", "Invalid revision.")

    @api.model_create_multi
    def create(self, vals_list):
        if any("default_" + field in self.env.context for field in _METADATA):
            raise AccessError(_("Order ownership defaults are forbidden."))
        for vals in vals_list:
            if _METADATA.intersection(vals):
                raise AccessError(_("Ownership is assigned after order creation."))
        orders = super().create(vals_list)
        if any(o.gt_handover_state != "unassigned" or o.gt_revision or o.gt_owner_device_id
               or o.gt_owner_user_id or o.gt_assigned_at or o.gt_handover_protected for o in orders):
            raise AccessError(_("Invalid initial order metadata."))
        return orders

    def write(self, vals):
        if _METADATA.intersection(vals):
            if vals.get("gt_revision", 0) < 0 or (self.env.su and vals.get("gt_owner_device_id")):
                raise ValidationError(_("Invalid ownership metadata."))
            raise AccessError(_("Only the handover engine can change ownership."))
        result = super().write(vals)
        if "state" in vals and vals["state"] != "draft":
            self._gt_close("Order finalized")
        return result

    def _gt_store(self, values):
        self.ensure_one()
        if not values.keys() <= _METADATA:
            raise ValidationError(_("Unexpected order fields."))
        return super(PosOrder, self.with_context({})).write(values)

    def _gt_close(self, reason):
        for order in self.sudo().sorted("id"):
            if order.gt_handover_state in ("owned", "handover_pending"):
                order._gt_lock_order()
                if order.gt_handover_state in ("owned", "handover_pending"):
                    order._gt_transition("close", order._gt_pending(), reason=reason)

    @api.ondelete(at_uninstall=False)
    def _gt_close_before_delete(self):
        self._gt_close("Order removed")


class PosSession(models.Model):
    _inherit = "pos.session"

    def write(self, vals):
        result = super().write(vals)
        if vals.get("state") == "closed":
            self.flush_recordset(["state"])
            drafts = self.env["pos.order"].sudo().search([
                ("session_id", "in", self.ids), "|", ("state", "=", "draft"),
                ("gt_handover_state", "in", ["owned", "handover_pending"]),
            ])
            # Include unassigned drafts so a concurrent first claim forces retry.
            _lock(drafts, exclusive=True)
            drafts._gt_close("Session closed")
        return result
