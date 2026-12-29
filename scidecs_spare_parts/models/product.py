# -*- coding: utf-8 -*-
from odoo import _
from odoo import api, fields, models
from odoo.exceptions import ValidationError

from .parts_number import LINK_LENGTH, number_key, plain, trigram_index


class ProductTemplate(models.Model):
    _inherit = "product.template"

    parts_brand_id = fields.Many2one("parts.brand", string="Part Brand", index="btree_not_null")
    parts_number_ids = fields.One2many("parts.number", "product_tmpl_id", string="Other Numbers")
    parts_fitment_ids = fields.One2many("parts.fitment", "product_tmpl_id", string="Fits")
    parts_place_ids = fields.One2many("parts.place", "product_tmpl_id", string="Shelf and Minimum")
    parts_universal = fields.Boolean(string="Fits Every Vehicle", help="Oil, bulbs, tape: shown for every vehicle.")
    parts_core_amount = fields.Float(string="Core Deposit", digits="Product Price", help="Charged with the part and given back when the old part comes in.")
    parts_warranty_months = fields.Integer(string="Warranty (Months)")
    parts_replaced_by_id = fields.Many2one("product.template", string="Replaced By", index="btree_not_null", ondelete="set null",
                                           help="The part to sell instead of this one.")
    parts_text = fields.Text(compute="_compute_parts_text", store=True, help="Everything the counter search looks in.")

    def init(self):
        super().init()
        trigram_index(self.env.cr, "product_template_parts_text_trgm", "product_template", "parts_text")

    @api.depends("name", "default_code", "product_variant_ids.default_code", "parts_brand_id.name", "categ_id.name",
                 "parts_number_ids.key", "parts_number_ids.name")
    def _compute_parts_text(self):
        langs = [code for code, _name in self.env["res.lang"].get_installed()]
        for part in self:
            words = [part.with_context(lang=lang).name for lang in langs] + [part.default_code, part.parts_brand_id.name, part.categ_id.name]
            for number in part.product_variant_ids.mapped("default_code") + part.parts_number_ids.mapped("name"):
                words += [number, number_key(number)]
            part.parts_text = " ".join(dict.fromkeys(plain(word) for word in words if word))

    @api.constrains("parts_core_amount", "parts_warranty_months")
    def _check_parts_amounts(self):
        for part in self:
            if part.parts_core_amount < 0 or part.parts_warranty_months < 0:
                raise ValidationError(_("The deposit and the warranty of %s can't be negative.", part.name))

    @api.constrains("parts_replaced_by_id")
    def _check_parts_replaced_by(self):
        for part in self:
            seen, other = part, part.parts_replaced_by_id
            while other:
                if other in seen:
                    raise ValidationError(_("%s can't be replaced by itself, also not through other parts.", part.name))
                seen |= other
                other = other.parts_replaced_by_id

    def _parts_successor(self):
        """The part sold today: follows "Replaced By" to its end."""
        self.ensure_one()
        part = self
        while part.parts_replaced_by_id:
            part = part.parts_replaced_by_id
        return part


class ProductProduct(models.Model):
    _inherit = "product.product"

    parts_key = fields.Char(compute="_compute_parts_key", store=True, index=True)

    def init(self):
        super().init()
        trigram_index(self.env.cr, "product_product_parts_key_trgm", "product_product", "parts_key")

    @api.depends("default_code")
    def _compute_parts_key(self):
        for product in self:
            product.parts_key = number_key(product.default_code) or False

    def _parts_linked(self):
        """{product id: [template ids]} of parts that share a number, own or other, with each product."""
        if not self:
            return {}
        self.env.flush_all()
        self.env.cr.execute("""
            WITH mine AS (
                SELECT id AS pid, product_tmpl_id AS tid, parts_key AS key FROM product_product WHERE id = ANY(%(ids)s) AND length(parts_key) >= %(len)s
                UNION SELECT p.id, p.product_tmpl_id, n.key FROM product_product p JOIN parts_number n ON n.product_tmpl_id = p.product_tmpl_id
                       WHERE p.id = ANY(%(ids)s) AND length(n.key) >= %(len)s)
            SELECT DISTINCT pid, other FROM (
                SELECT m.pid, m.tid, p.product_tmpl_id AS other FROM mine m JOIN product_product p ON p.parts_key = m.key AND p.active
                UNION SELECT m.pid, m.tid, n.product_tmpl_id FROM mine m JOIN parts_number n ON n.key = m.key) x
            WHERE other <> tid ORDER BY pid, other""", {"ids": self.ids, "len": LINK_LENGTH})
        linked = {product_id: [] for product_id in self.ids}
        for product_id, template_id in self.env.cr.fetchall():
            linked[product_id].append(template_id)
        return linked
