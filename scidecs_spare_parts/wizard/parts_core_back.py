# -*- coding: utf-8 -*-
from odoo import api, fields, models

from ..models.compat import QTY_DIGITS


class PartsCoreBack(models.TransientModel):
    _name = "parts.core.back"
    _description = "Old part came back"

    core_id = fields.Many2one("parts.core", string="Deposit", required=True, ondelete="cascade", readonly=True)
    shop_id = fields.Many2one(related="core_id.shop_id")
    company_id = fields.Many2one(related="core_id.company_id")
    currency_id = fields.Many2one(related="core_id.currency_id")
    open_qty = fields.Float(related="core_id.open_qty")
    last_day = fields.Date(related="core_id.last_day")
    quantity = fields.Float(required=True, digits=QTY_DIGITS)
    amount = fields.Monetary(compute="_compute_amount", string="Deposit Without Tax")
    journal_id = fields.Many2one("account.journal", string="Pay Out From", domain="[('type', 'in', ('cash', 'bank')), ('company_id', '=', company_id)]",
                                 help="Empty: the credit stays on the customer's account, or lowers an unpaid invoice.")

    @api.model
    def default_get(self, names):
        vals = super().default_get(names)
        core = self.env["parts.core"].browse(vals.get("core_id"))
        if core:
            vals["quantity"] = core.open_qty
        return vals

    @api.depends("quantity", "core_id")
    def _compute_amount(self):
        for wizard in self:
            wizard.amount = wizard.quantity * wizard.core_id.amount

    def action_confirm(self):
        self.ensure_one()
        self.core_id._take_back(self.quantity, self.core_id.shop_id._pay_journal(self.journal_id.id))
        return {"type": "ir.actions.act_window_close"}
