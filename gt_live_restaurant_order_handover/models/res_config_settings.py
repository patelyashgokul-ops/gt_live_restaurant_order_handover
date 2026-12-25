from odoo import fields, models


class ResConfigSettings(models.TransientModel):
    _inherit = "res.config.settings"

    pos_gt_device_registration = fields.Boolean(
        related="pos_config_id.gt_device_registration", readonly=False,
    )
    pos_gt_handover_protected = fields.Boolean(related="pos_config_id.gt_handover_protected")
