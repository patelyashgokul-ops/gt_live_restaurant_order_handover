from odoo import _, api, fields, models
from odoo.exceptions import AccessError, ValidationError


class History(models.AbstractModel):
    _name = "gt.pos.handover.history"
    _description = "Server controlled handover history"
    _order = "id desc"

    order_id = fields.Many2one("pos.order", index=True, ondelete="set null")
    order_uuid = fields.Char(required=True, index=True)
    company_id = fields.Many2one("res.company", required=True, ondelete="restrict")
    config_id = fields.Many2one("pos.config", ondelete="set null")
    session_id = fields.Many2one("pos.session", ondelete="set null")

    @api.model_create_multi
    def create(self, vals_list):
        raise AccessError(_("Only the handover engine can record history."))

    @api.model
    def _record(self, order, **values):
        history = self.with_context({}).sudo()
        return super(History, history).create(dict(
            values, order_id=order.id, order_uuid=order.uuid, company_id=order.company_id.id,
            config_id=order.config_id.id, session_id=order.session_id.id,
        ))

    def write(self, vals):
        raise AccessError(_("Handover history is read-only."))

    @api.ondelete(at_uninstall=False)
    def _unlink_except_uninstall(self):
        raise AccessError(_("Handover history must be retained."))


class Request(models.Model):
    _name = "gt.pos.handover.request"
    _inherit = "gt.pos.handover.history"
    _description = "Restaurant handover request"
    _rec_name = "request_uuid"

    request_uuid = fields.Char(required=True)
    table_id = fields.Many2one("restaurant.table", ondelete="set null")
    source_device_id = fields.Many2one("gt.pos.handover.device", required=True)
    source_user_id = fields.Many2one("res.users", required=True)
    target_device_id = fields.Many2one("gt.pos.handover.device", required=True)
    target_user_id = fields.Many2one("res.users", required=True)
    draft_digest = fields.Char()
    base_revision = fields.Integer(required=True)
    pending_revision = fields.Integer(required=True)
    state = fields.Selection([
        ("pending", "Pending"), ("accepted", "Accepted"),
        ("rejected", "Rejected"), ("cancelled", "Cancelled"),
    ], required=True)
    requested_at = fields.Datetime(required=True)
    resolved_at = fields.Datetime()
    resolved_by = fields.Many2one("res.users", ondelete="restrict")
    handover_note = fields.Text()
    resolution_reason = fields.Text()
    event_ids = fields.One2many("gt.pos.handover.event", "request_id", readonly=True)

    _unique_reference = models.Constraint("UNIQUE(request_uuid)")
    _one_pending = models.UniqueIndex("(order_id) WHERE state = 'pending'")
    _different = models.Constraint("CHECK(source_device_id <> target_device_id)")
    _step = models.Constraint("CHECK(pending_revision = base_revision + 1)")

    def _resolve(self, state, actor, when, reason):
        self.ensure_one()
        if self.state != "pending" or state not in ("accepted", "rejected", "cancelled"):
            raise ValidationError(_("Invalid handover resolution."))
        return super(History, self.with_context({}).sudo()).write({
            "state": state, "resolved_at": when, "resolved_by": actor,
            "resolution_reason": reason,
        })


class Operation(models.Model):
    _name = "gt.pos.handover.operation"
    _inherit = "gt.pos.handover.history"
    _description = "Restaurant ownership operation"
    _rec_name = "operation_uuid"

    operation_uuid = fields.Char(required=True)
    actor_user_id = fields.Many2one("res.users", required=True)
    actor_device_id = fields.Many2one("gt.pos.handover.device", required=True)
    action = fields.Char(required=True)
    fingerprint = fields.Char(required=True)
    resulting_revision = fields.Integer(required=True)
    request_uuid = fields.Char()

    _unique_operation = models.Constraint("UNIQUE(operation_uuid)")

    def _outcome(self):
        return {"revision": self.resulting_revision, "request_uuid": self.request_uuid or False}


class Event(models.Model):
    _name = "gt.pos.handover.event"
    _inherit = "gt.pos.handover.history"
    _description = "Restaurant ownership event"
    _rec_name = "event_type"

    request_id = fields.Many2one("gt.pos.handover.request", index=True, ondelete="restrict")
    operation_id = fields.Many2one("gt.pos.handover.operation", ondelete="restrict")
    event_type = fields.Selection([
        ("ownership_assigned", "Assigned"), ("handover_requested", "Requested"),
        ("handover_accepted", "Accepted"), ("handover_rejected", "Rejected"),
        ("handover_cancelled", "Cancelled"), ("manager_takeover", "Manager takeover"),
        ("ownership_closed", "Closed"),
    ], required=True)
    actor_user_id = fields.Many2one("res.users", required=True)
    actor_device_id = fields.Many2one("gt.pos.handover.device", ondelete="restrict")
    previous_owner_device_id = fields.Many2one("gt.pos.handover.device", ondelete="restrict")
    new_owner_device_id = fields.Many2one("gt.pos.handover.device", ondelete="restrict")
    previous_owner_user_id = fields.Many2one("res.users", ondelete="restrict")
    new_owner_user_id = fields.Many2one("res.users", ondelete="restrict")
    previous_state = fields.Char(required=True)
    new_state = fields.Char(required=True)
    previous_revision = fields.Integer(required=True)
    resulting_revision = fields.Integer(required=True)
    event_timestamp = fields.Datetime(required=True)
    reason = fields.Text()
