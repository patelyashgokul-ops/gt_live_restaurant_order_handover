from odoo import _, api, fields, models
from odoo.exceptions import AccessError, ValidationError


class PosConfig(models.Model):
    _inherit = "pos.config"

    gt_handover_protected = fields.Boolean("Protected restaurant workflow", copy=False)
    gt_device_registration = fields.Boolean("Allow device registration", copy=False)

    _gt_disabled = models.Constraint(
        "CHECK (gt_handover_protected IS NOT TRUE)",
        "Order protection is not available in this version.",
    )

    @api.constrains("gt_device_registration", "gt_handover_protected", "module_pos_restaurant",
                    "module_pos_hr", "company_id")
    def _check_gt_policy(self):
        for config in self:
            if config.gt_handover_protected:
                raise ValidationError(_("Order protection is not available in this version."))
            if config.gt_device_registration and not config.module_pos_restaurant:
                raise ValidationError(_("Device registration requires restaurant mode."))
            if config.gt_device_registration and config.module_pos_hr:
                raise ValidationError(_("Device registration requires individual Odoo logins."))

    def _check_gt_manager(self):
        if not self.env.user.has_group("point_of_sale.group_pos_manager"):
            raise AccessError(_("Only POS managers can configure device registration."))
        if any(config.company_id != self.env.company for config in self):
            raise AccessError(_("Switch to the POS company first."))

    @api.model_create_multi
    def create(self, vals_list):
        configs = super().create(vals_list)
        enabled = configs.filtered("gt_device_registration")
        if enabled:
            enabled._check_gt_manager()
        return configs

    def write(self, vals):
        if {"gt_handover_protected", "gt_device_registration"} & vals.keys():
            self._check_gt_manager()
            if vals.get("gt_handover_protected"):
                raise ValidationError(_("Order protection is not available in this version."))
        if "company_id" in vals and any(
            (c.gt_device_registration or vals.get("gt_device_registration"))
            and c.company_id.id != vals["company_id"] for c in self
        ):
            raise ValidationError(_("Disable device registration before changing company."))
        return super().write(vals)
