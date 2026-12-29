# -*- coding: utf-8 -*-
from odoo import _
from odoo import api, fields, models
from odoo.exceptions import ValidationError

from .compat import QTY_DIGITS, sql_constraints


class PartsPlace(models.Model):
    _name = "parts.place"
    _description = "Shelf and minimum of a part in a shop"
    _order = "shop_id, id"

    product_tmpl_id = fields.Many2one("product.template", string="Part", required=True, ondelete="cascade", index=True)
    product_id = fields.Many2one("product.product", string="Variant", domain="[('product_tmpl_id', '=', product_tmpl_id)]", ondelete="cascade", index=True)
    shop_id = fields.Many2one("parts.shop", required=True, ondelete="cascade", index=True, default=lambda self: self.env["parts.shop"]._get()[:1])
    company_id = fields.Many2one(related="shop_id.company_id", store=True, index=True)
    shelf = fields.Char(help="Where the counter finds it, for example B-04-2.")
    min_qty = fields.Float(string="Minimum", digits=QTY_DIGITS, help="Below this the part is on the reorder list.")
    max_qty = fields.Float(string="Order Up To", digits=QTY_DIGITS)

    sql_constraints(
        locals(), ("place_uniq", "UNIQUE(product_id, shop_id)", "This part already has a line for this shop."),
        ("numbers", "CHECK(min_qty >= 0 AND max_qty >= 0)", "The minimum can't be negative."))

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get("product_id") and not vals.get("product_tmpl_id"):
                vals["product_tmpl_id"] = self.env["product.product"].browse(vals["product_id"]).product_tmpl_id.id
        places = super().create(vals_list)
        for place in places.filtered(lambda p: not p.product_id):
            place.product_id = place.product_tmpl_id.product_variant_ids[:1]
        return places

    @api.constrains("product_id", "product_tmpl_id", "min_qty", "max_qty")
    def _check_place(self):
        for place in self:
            if place.product_id and place.product_id.product_tmpl_id != place.product_tmpl_id:
                raise ValidationError(_("Choose a variant of the same part."))
            if place.max_qty and place.max_qty < place.min_qty:
                raise ValidationError(_("Order up to must be at least the minimum of %s.", place.product_tmpl_id.name))
