# -*- coding: utf-8 -*-
from odoo import _
import re
import unicodedata

from odoo import api, fields, models
from odoo.exceptions import ValidationError

from .compat import sql_constraints

# Shorter keys are not used to link parts to each other: "1" or "NA" would join everything.
LINK_LENGTH = 4


def number_key(text):
    """``04465-0k 240`` and ``044650K240`` are the same number."""
    return re.sub(r"[\W_]", "", text or "").upper()


def plain(text):
    """Lower case without accents, for the name search."""
    text = unicodedata.normalize("NFKD", (text or "").lower())
    return "".join(c for c in text if not unicodedata.combining(c))


def trigram_index(cr, name, table, column):
    """Makes "contains" searches fast. PostgreSQL's pg_trgm is part of every database Odoo creates; without it search works, only slower."""
    cr.execute("SELECT 1 FROM pg_extension WHERE extname = 'pg_trgm'")
    if cr.fetchone():
        cr.execute("CREATE INDEX IF NOT EXISTS %s ON %s USING gin (%s gin_trgm_ops)" % (name, table, column))


class PartsBrand(models.Model):
    _name = "parts.brand"
    _description = "Part brand"
    _order = "name"

    name = fields.Char(required=True)
    active = fields.Boolean(default=True)

    sql_constraints(locals(), ("name_uniq", "UNIQUE(name)", "This brand is already in the list."))


class PartsNumber(models.Model):
    _name = "parts.number"
    _description = "Other number of a part"
    _order = "kind, id"

    product_tmpl_id = fields.Many2one("product.template", string="Part", required=True, ondelete="cascade", index=True)
    name = fields.Char(string="Number", required=True)
    key = fields.Char(compute="_compute_key", store=True, index=True)
    kind = fields.Selection([("original", "Original (OEM)"), ("alternative", "Other Brand"), ("replaced", "Replaced, Old Number")],
                            required=True, default="original")
    brand = fields.Char(string="Brand or Make", help="Whose number it is.")

    sql_constraints(locals(), ("number_uniq", "UNIQUE(product_tmpl_id, key)", "This number is already on the part."))

    def init(self):
        trigram_index(self.env.cr, "parts_number_key_trgm", "parts_number", "key")

    @api.depends("name")
    def _compute_key(self):
        for number in self:
            number.key = number_key(number.name)

    @api.constrains("name")
    def _check_name(self):
        for number in self:
            if not number_key(number.name):
                raise ValidationError(_("A part number needs letters or digits."))
