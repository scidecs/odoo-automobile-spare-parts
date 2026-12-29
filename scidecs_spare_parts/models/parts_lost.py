# -*- coding: utf-8 -*-
from odoo import api, fields, models
from odoo.exceptions import ValidationError

from .compat import QTY_DIGITS, refuse_values, without_defaults
from .parts_number import number_key

PROTECTED = ("handled", "user_id")


class PartsLostReason(models.Model):
    _name = "parts.lost.reason"
    _description = "Reason for a lost sale"
    _order = "sequence, id"

    name = fields.Char(required=True, translate=True)
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    reorder = fields.Boolean(string="Counts for Reordering", default=True, help="Off for reasons such as the price: more stock would not have helped.")


class PartsLost(models.Model):
    _name = "parts.lost"
    _description = "Lost sale"
    _order = "date desc, id desc"

    date = fields.Datetime(required=True, default=fields.Datetime.now, index=True)
    shop_id = fields.Many2one("parts.shop", required=True, default=lambda self: self.env["parts.shop"]._get()[:1], index=True)
    company_id = fields.Many2one(related="shop_id.company_id", store=True, index=True)
    currency_id = fields.Many2one(related="company_id.currency_id")
    user_id = fields.Many2one("res.users", string="Seller", default=lambda self: self.env.user, readonly=True)
    product_id = fields.Many2one("product.product", string="Part", index="btree_not_null", ondelete="set null")
    asked = fields.Char(string="Asked For", help="What the customer asked for: a number or a name.")
    asked_key = fields.Char(compute="_compute_asked_key", store=True, index=True)
    quantity = fields.Float(default=1, required=True, digits=QTY_DIGITS)
    price = fields.Monetary(string="Price Then", help="Price for this customer without tax settings applied.")
    value = fields.Monetary(compute="_compute_value", store=True, string="Lost Value")
    reason_id = fields.Many2one("parts.lost.reason", required=True, ondelete="restrict")
    partner_id = fields.Many2one("res.partner", string="Customer")
    make_id = fields.Many2one("parts.make", ondelete="set null")
    model_id = fields.Many2one("parts.model", ondelete="set null")
    vehicle = fields.Char()
    note = fields.Char()
    handled = fields.Boolean(string="On a Purchase Order", readonly=True, copy=False)

    @api.depends("asked")
    def _compute_asked_key(self):
        for lost in self:
            lost.asked_key = number_key(lost.asked) or False

    @api.depends("quantity", "price")
    def _compute_value(self):
        for lost in self:
            lost.value = lost.quantity * lost.price

    @api.depends("product_id", "asked")
    def _compute_display_name(self):
        for lost in self:
            lost.display_name = lost.product_id.display_name or lost.asked or self.env._("Lost sale")

    @api.constrains("product_id", "asked", "quantity", "price")
    def _check_lost(self):
        for lost in self:
            if not lost.product_id and not (lost.asked or "").strip():
                raise ValidationError(self.env._("Say what was asked for: a part, a number or a name."))
            if lost.quantity <= 0 or lost.price < 0:
                raise ValidationError(self.env._("The quantity must be more than zero and the price can't be negative."))

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.su:
            self = without_defaults(self, PROTECTED)
            for vals in vals_list:
                refuse_values(self, vals, PROTECTED)
        return super(PartsLost, self).create(vals_list)

    def write(self, vals):
        if not self.env.su:
            refuse_values(self, vals, PROTECTED)
        return super().write(vals)
