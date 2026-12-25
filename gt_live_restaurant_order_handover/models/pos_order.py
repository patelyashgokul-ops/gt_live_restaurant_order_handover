from odoo import _, api, fields, models
from odoo.exceptions import AccessError, ValidationError


class PosOrder(models.Model):
    _inherit = "pos.order"

    gt_handover_protected = fields.Boolean(readonly=True, copy=False)
    gt_owner_device_id = fields.Many2one("gt.pos.handover.device", readonly=True, copy=False)
    gt_owner_user_id = fields.Many2one("res.users", readonly=True, copy=False)
    gt_revision = fields.Integer(default=0, required=True, readonly=True, copy=False)
    gt_handover_state = fields.Selection(
        [("unassigned", "Unassigned")], default="unassigned", required=True, readonly=True, copy=False,
    )

    _gt_revision_valid = models.Constraint("CHECK (gt_revision >= 0)", "Invalid revision.")

    @api.constrains("gt_revision", "gt_handover_protected", "gt_owner_device_id",
                    "gt_owner_user_id", "gt_handover_state", "session_id", "company_id")
    def _check_gt_metadata(self):
        for order in self:
            if order.gt_revision < 0:
                raise ValidationError(_("Revision cannot be negative."))
            device = order.gt_owner_device_id
            if device and not self.env.su:
                raise AccessError(_("Only the server can assign an owner device."))
            if device and (
                device.company_id != order.company_id or device.config_id != order.config_id
                or device.session_id != order.session_id or device.user_id != order.gt_owner_user_id
                or device.revoked_at or device.session_id.state != "opened"
                or not device.config_id.gt_device_registration
                or device.config_id.current_session_id != order.session_id
            ):
                raise ValidationError(_("Invalid owner for this restaurant session."))
            # Fail closed even for context defaults and elevated native create paths.
            if (device or order.gt_owner_user_id or order.gt_revision or order.gt_handover_protected
                    or order.gt_handover_state != "unassigned"):
                raise AccessError(_("Order protection metadata is reserved for server use."))
