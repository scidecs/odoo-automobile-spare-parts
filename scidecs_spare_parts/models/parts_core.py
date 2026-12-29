# -*- coding: utf-8 -*-
from datetime import timedelta

from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError

from .compat import QTY_DIGITS, check_access, compare_qty


class PartsCore(models.Model):
    """One deposit line of an order: how many old parts are out, and how many came back. Only the app's own steps write here."""
    _name = "parts.core"
    _description = "Core deposit"
    _order = "id desc"

    sale_line_id = fields.Many2one("sale.order.line", string="Deposit Line", required=True, ondelete="cascade", index=True)
    order_id = fields.Many2one(related="sale_line_id.order_id", store=True, index=True)
    product_id = fields.Many2one(related="sale_line_id.parts_core_line_id.product_id", store=True, string="Part")
    partner_id = fields.Many2one(related="order_id.partner_id", store=True, string="Customer", index=True)
    shop_id = fields.Many2one("parts.shop", required=True, index=True)
    company_id = fields.Many2one(related="order_id.company_id", store=True, index=True)
    currency_id = fields.Many2one(related="order_id.currency_id")
    amount = fields.Float(related="sale_line_id.price_unit", string="Deposit Each", digits="Product Price")
    date = fields.Date(string="Sold On", compute="_compute_dates", store=True)
    last_day = fields.Date(compute="_compute_dates", store=True)
    quantity = fields.Float(string="Handed Over", digits=QTY_DIGITS)
    returned_qty = fields.Float(string="Came Back", digits=QTY_DIGITS)
    open_qty = fields.Float(string="Still Out", compute="_compute_open_qty", store=True, digits=QTY_DIGITS)
    open_amount = fields.Monetary(string="Deposit Held", compute="_compute_open_qty", store=True)
    cancelled = fields.Boolean()
    state = fields.Selection([("waiting", "Not Delivered"), ("open", "Old Part Expected"), ("done", "Settled"), ("cancel", "Cancelled")],
                             string="Status", compute="_compute_open_qty", store=True)
    credit_ids = fields.Many2many("account.move", string="Credit Notes")

    @api.depends("order_id.date_order", "shop_id.core_days", "sale_line_id.invoice_lines.move_id.state", "sale_line_id.invoice_lines.move_id.invoice_date")
    def _compute_dates(self):
        for core in self:
            core.date = core.sale_line_id._parts_sold_on() if core.sale_line_id else False
            core.last_day = core.date + timedelta(days=core.shop_id.core_days) if core.date and core.shop_id.core_days else False

    @api.depends("quantity", "returned_qty", "cancelled", "sale_line_id.price_unit")
    def _compute_open_qty(self):
        for core in self:
            core.open_qty = 0 if core.cancelled else max(0, core.quantity - core.returned_qty)
            core.open_amount = core.open_qty * core.sale_line_id.price_unit
            core.state = "cancel" if core.cancelled else "open" if core.open_qty else "done" if core.quantity else "waiting"

    @api.depends("product_id", "order_id")
    def _compute_display_name(self):
        for core in self:
            core.display_name = "%s, %s" % (core.product_id.display_name or "", core.order_id.name or "")

    def _sync(self):
        """A deposit is charged for the parts that left the shop, not for those still to come."""
        for core in self.filtered(lambda c: not c.cancelled and c.order_id.state in ("sale", "done")):
            line = core.sale_line_id
            quantity = min(line.product_uom_qty, line.parts_core_line_id._parts_pieces(line.parts_core_line_id._parts_shipped())) if line.parts_core_line_id else line.product_uom_qty
            if quantity != core.quantity:
                core.quantity = quantity
            if line.qty_delivered != core.quantity - core.returned_qty:
                line.qty_delivered = core.quantity - core.returned_qty

    def _check_take_back(self, quantity):
        """The rules for giving a deposit back."""
        self.ensure_one()
        if self.state != "open":
            raise UserError(self.env._("No old part is expected for %s.", self.display_name))
        if quantity <= 0 or compare_qty(self.env, quantity, self.open_qty) > 0:
            raise UserError(self.env._("Between 0 and %s old parts can come back.", "%g" % self.open_qty))
        if self.last_day and fields.Date.context_today(self) > self.last_day and not self.env["parts.shop"]._is_manager():
            raise AccessError(self.env._("The last day was %s. A manager can still give the deposit back.", self.last_day))

    def _take_back(self, quantity, journal=None):
        """Old parts came in: credit note for their deposit, paid out at once when a journal is given."""
        self.ensure_one()
        self.env["parts.shop"]._need_seller()
        check_access(self, "read")
        self.sudo().sale_line_id._parts_lock()
        self._check_take_back(quantity)
        core = self.sudo()
        credits = self.order_id._parts_credit([(core.sale_line_id, quantity, True)], self.env._("Core returned, %s", self.order_id.name), journal)
        core.write({"returned_qty": core.returned_qty + quantity, "credit_ids": [(4, credit.id) for credit in credits]})
        core._sync()
        return credits

    def action_take_back(self):
        self.ensure_one()
        return {"type": "ir.actions.act_window", "name": self.env._("Old Part Came Back"), "res_model": "parts.core.back", "view_mode": "form",
                "views": [(False, "form")], "target": "new", "context": {"default_core_id": self.id}}
