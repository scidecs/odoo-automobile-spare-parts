# -*- coding: utf-8 -*-
from odoo import api, fields, models
from odoo.exceptions import ValidationError

from .compat import NO_SUM, sql_constraints

FIRST_YEAR = 1900


def check_years(records):
    for record in records:
        for year in (record.year_from, record.year_to):
            if year and not FIRST_YEAR <= year <= fields.Date.today().year + 3:
                raise ValidationError(records.env._("%s is not a possible year.", year))
        if record.year_from and record.year_to and record.year_from > record.year_to:
            raise ValidationError(records.env._("The first year can't be after the last year."))


def years_text(first, last):
    """2015-2019, from 2015, to 2019 or nothing."""
    if first and last:
        return str(first) if first == last else "%s-%s" % (first, last)
    return "%s-" % first if first else "-%s" % last if last else ""


class PartsMake(models.Model):
    _name = "parts.make"
    _description = "Vehicle make"
    _order = "name"

    name = fields.Char(required=True)
    active = fields.Boolean(default=True)
    model_ids = fields.One2many("parts.model", "make_id", string="Models")
    model_count = fields.Integer(compute="_compute_model_count", string="Number of Models")

    sql_constraints(locals(), ("name_uniq", "UNIQUE(name)", "This make is already in the list."))

    @api.depends("model_ids")
    def _compute_model_count(self):
        for make in self:
            make.model_count = len(make.model_ids)


class PartsModel(models.Model):
    _name = "parts.model"
    _description = "Vehicle model"
    _order = "make_id, name"

    name = fields.Char(required=True)
    active = fields.Boolean(default=True)
    make_id = fields.Many2one("parts.make", required=True, ondelete="cascade", index=True)
    year_from = fields.Integer(string="Built From", **NO_SUM)
    year_to = fields.Integer(string="Built To", help="Leave empty while it is still built.", **NO_SUM)
    engine_ids = fields.One2many("parts.engine", "model_id", string="Engines")
    fitment_count = fields.Integer(compute="_compute_fitment_count", string="Parts That Fit")

    sql_constraints(locals(), ("name_uniq", "UNIQUE(make_id, name)", "This model is already in the list."))

    _check_years = api.constrains("year_from", "year_to")(check_years)

    @api.depends("make_id.name", "name")
    def _compute_display_name(self):
        for model in self:
            model.display_name = " ".join(filter(None, (model.make_id.name, model.name)))

    def action_open_form(self):
        self.ensure_one()
        return {"type": "ir.actions.act_window", "res_model": self._name, "res_id": self.id, "view_mode": "form", "views": [(False, "form")]}

    def _compute_fitment_count(self):
        for model in self:
            model.fitment_count = self.env["parts.fitment"].search_count([("model_id", "=", model.id)])

    def write(self, vals):
        if "make_id" in vals and any(model.make_id.id != vals["make_id"] for model in self) and self.env["parts.fitment"].sudo().search_count(
                [("model_id", "in", self.ids)], limit=1):
            raise ValidationError(self.env._("Parts are listed for this model, so its make can't change. Rename it instead."))
        return super().write(vals)


class PartsEngine(models.Model):
    _name = "parts.engine"
    _description = "Engine or version of a vehicle model"
    _order = "model_id, name"

    name = fields.Char(string="Engine or Version", required=True, help="For example 1.4 petrol, or an engine code.")
    active = fields.Boolean(default=True)
    model_id = fields.Many2one("parts.model", required=True, ondelete="cascade", index=True)
    make_id = fields.Many2one(related="model_id.make_id", store=True)

    sql_constraints(locals(), ("name_uniq", "UNIQUE(model_id, name)", "This engine is already in the list."))


class PartsFitment(models.Model):
    _name = "parts.fitment"
    _description = "Vehicle a part fits"
    _order = "make_id, model_id, year_from, id"

    product_tmpl_id = fields.Many2one("product.template", string="Part", required=True, ondelete="cascade", index=True)
    make_id = fields.Many2one("parts.make", required=True, ondelete="restrict", index=True)
    model_id = fields.Many2one("parts.model", domain="[('make_id', '=', make_id)]", ondelete="restrict", index=True,
                               help="Empty: every model of this make.")
    engine_id = fields.Many2one("parts.engine", string="Engine or Version", domain="[('model_id', '=', model_id)]", ondelete="restrict",
                                help="Empty: every engine.")
    year_from = fields.Integer(string="From Year", help="Empty: from the first year.", **NO_SUM)
    year_to = fields.Integer(string="To Year", help="Empty: until today.", **NO_SUM)
    position = fields.Char(help="For example front, rear left.")
    note = fields.Char(help="Anything the counter must know, such as a chassis number limit.")

    _check_years = api.constrains("year_from", "year_to")(check_years)

    @api.constrains("make_id", "model_id", "engine_id")
    def _check_vehicle(self):
        for fit in self:
            if fit.model_id and fit.model_id.make_id != fit.make_id:
                raise ValidationError(self.env._("%(model)s is not a model of %(make)s.", model=fit.model_id.name, make=fit.make_id.name))
            if fit.engine_id and fit.engine_id.model_id != fit.model_id:
                raise ValidationError(self.env._("The engine %(engine)s does not belong to %(model)s.", engine=fit.engine_id.name, model=fit.model_id.name or "-"))

    @api.onchange("make_id")
    def _onchange_make_id(self):
        if self.model_id.make_id != self.make_id:
            self.model_id = False

    @api.onchange("model_id")
    def _onchange_model_id(self):
        if self.engine_id.model_id != self.model_id:
            self.engine_id = False

    @api.depends("make_id.name", "model_id.name", "engine_id.name", "year_from", "year_to")
    def _compute_display_name(self):
        for fit in self:
            fit.display_name = " ".join(filter(None, (fit.make_id.name, fit.model_id.name, fit.engine_id.name, years_text(fit.year_from, fit.year_to))))
