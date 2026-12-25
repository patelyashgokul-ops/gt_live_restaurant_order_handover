import hashlib
import secrets
from uuid import uuid4

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, ValidationError


class HandoverDevice(models.Model):
    _name = "gt.pos.handover.device"
    _description = "Restaurant POS device"
    _rec_name = "identifier"
    _check_company_auto = True

    identifier = fields.Char(required=True, readonly=True, copy=False)
    company_id = fields.Many2one("res.company", required=True, readonly=True)
    config_id = fields.Many2one("pos.config", required=True, readonly=True, check_company=True)
    session_id = fields.Many2one("pos.session", required=True, readonly=True, check_company=True)
    user_id = fields.Many2one("res.users", required=True, readonly=True, check_company=True)
    credential_digest = fields.Char(
        required=True, readonly=True, copy=False, exportable=False, groups="base.group_system",
    )
    revoked_at = fields.Datetime(readonly=True, copy=False)

    _identifier_unique = models.Constraint("UNIQUE(identifier)", "Duplicate device identifier.")
    _active_unique = models.UniqueIndex(
        "(session_id, user_id) WHERE revoked_at IS NULL",
        "Revoke the existing device before registering a replacement.",
    )

    @api.model
    def _authorized_session(self, config_id):
        denied = _("This restaurant session is not authorized.")
        if (self.env.su or not self.env.user.active or not self.env.user._is_internal()
                or not self.env.user.has_group("point_of_sale.group_pos_user")):
            raise AccessError(denied)
        config = self.env["pos.config"].search([
            ("id", "=", config_id), ("company_id", "=", self.env.company.id),
            ("active", "=", True), ("module_pos_restaurant", "=", True),
            ("gt_device_registration", "=", True), ("module_pos_hr", "=", False),
        ], limit=1)
        session = config.current_session_id
        if (not session or session.state != "opened" or session.config_id != config
                or session.company_id != self.env.company):
            raise AccessError(denied)
        session.check_access("read")
        return session

    @api.model
    def _register_device(self, config_id):
        session = self._authorized_session(config_id)
        if self.search_count([
            ("session_id", "=", session.id), ("user_id", "=", self.env.uid),
            ("revoked_at", "=", False),
        ]):
            raise ValidationError(_("Revoke the existing device first."))
        token = secrets.token_urlsafe(32)
        # Only server-built values cross the read-only ACL. Never return a sudo record.
        device = self.with_context({}).sudo().create({
            "identifier": str(uuid4()),
            "company_id": self.env.company.id,
            "config_id": session.config_id.id,
            "session_id": session.id,
            "user_id": self.env.uid,
            "credential_digest": hashlib.sha256(token.encode()).hexdigest(),
            "revoked_at": False,
        })
        return device.identifier, token

    @api.model
    def _authenticate_device(self, config_id, identifier, token):
        session = self._authorized_session(config_id)
        device = self.search([
            ("identifier", "=", identifier), ("user_id", "=", self.env.uid),
            ("session_id", "=", session.id), ("config_id", "=", config_id),
            ("company_id", "=", self.env.company.id), ("revoked_at", "=", False),
        ], limit=1)
        if not device or not isinstance(token, str) or not secrets.compare_digest(
            device.sudo().credential_digest, hashlib.sha256(token.encode()).hexdigest()
        ):
            raise AccessError(_("Invalid device credentials."))
        return device

    def _revoke(self):
        self.ensure_one()
        if self.env.su or not self.env.user.has_group("point_of_sale.group_pos_manager"):
            raise AccessError(_("Only POS managers can revoke devices."))
        self.check_access("read")
        if self.company_id != self.env.company:
            raise AccessError(_("Switch to the device company first."))
        if not self.revoked_at:
            self.with_context({}).sudo().write({"revoked_at": fields.Datetime.now()})
