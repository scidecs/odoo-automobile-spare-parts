# -*- coding: utf-8 -*-
from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError

from .compat import sql_constraints


class PartsShop(models.Model):
    _name = "parts.shop"
    _description = "Parts shop"
    _order = "sequence, id"

    name = fields.Char(required=True)
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    company_id = fields.Many2one("res.company", required=True, default=lambda self: self.env.company, index=True)
    warehouse_id = fields.Many2one("stock.warehouse", required=True, domain="[('company_id', '=', company_id)]", ondelete="restrict")
    walkin_partner_id = fields.Many2one("res.partner", string="Walk-in Customer", ondelete="restrict",
                                        help="Used when no customer is chosen at the counter.")
    journal_ids = fields.Many2many("account.journal", string="Payment Buttons", domain="[('type', 'in', ('cash', 'bank')), ('company_id', '=', company_id)]",
                                   help="Cash and bank journals offered at the counter.")
    max_discount = fields.Float(string="Seller Discount Limit (%)", default=10, help="Highest discount a seller may give at the counter. Managers may go further.")
    return_days = fields.Integer(string="Return Within (Days)", default=14, help="Later returns need a manager. 0 means every return needs a manager.")
    core_days = fields.Integer(string="Old Part Back Within (Days)", default=30, help="After this only a manager can give the deposit back. 0 means no last day.")
    lost_days = fields.Integer(string="Count Lost Sales of (Days)", default=60, help="How far back the reorder list looks at lost sales.")
    core_product_id = fields.Many2one("product.product", string="Deposit Product", domain="[('type', '=', 'service')]", ondelete="restrict",
                                      help="The service used for core deposits on orders and invoices. Set its taxes and account here.")
    damaged_location_id = fields.Many2one("stock.location", string="Location for Damaged Returns", ondelete="restrict",
                                          domain="[('usage', '=', 'internal'), ('company_id', '=', company_id)]",
                                          help="Outside the shop's stock, so these parts are not offered for sale.")

    pricelists_on = fields.Boolean(compute="_compute_pricelists_on")

    sql_constraints(
        locals(), ("warehouse_uniq", "UNIQUE(warehouse_id)", "This warehouse already has a shop."),
        ("numbers", "CHECK(max_discount >= 0 AND max_discount <= 100 AND return_days >= 0 AND core_days >= 0 AND lost_days >= 0)",
         "Days can't be negative and the discount limit is between 0 and 100."))

    def _compute_pricelists_on(self):
        self.pricelists_on = self.env.ref("product.group_product_pricelist") in self.env.ref("base.group_user").sudo()["all_implied_ids" if "all_implied_ids" in self.env["res.groups"]._fields else "trans_implied_ids"]

    def action_pricelists_on(self):
        """Customer price levels are Odoo price lists, a setting of Odoo Sales that is off in a new database. Odoo lets only administrators change it."""
        self.env["res.config.settings"].create({"group_product_pricelist": True}).execute()
        return {"type": "ir.actions.client", "tag": "reload"}

    @api.constrains("company_id", "warehouse_id", "journal_ids", "damaged_location_id")
    def _check_company_records(self):
        for shop in self:
            others = (shop.warehouse_id.company_id | shop.journal_ids.company_id | shop.damaged_location_id.company_id) - shop.company_id
            if others:
                raise ValidationError(self.env._("The warehouse, the journals and the location of %s must belong to its company.", shop.name))

    @api.model_create_multi
    def create(self, vals_list):
        shops = super().create(vals_list)
        shops._fill_in()
        return shops

    def _fill_in(self):
        """What a shop needs before the first sale. One deposit product and one walk-in customer per company."""
        for shop in self.sudo():
            company = shop.company_id
            env = shop.with_company(company).env
            other = shop.with_context(active_test=False).search([("company_id", "=", company.id), ("id", "!=", shop.id)], limit=1)
            if not shop.walkin_partner_id:
                shop.walkin_partner_id = other.walkin_partner_id or env["res.partner"].create({
                    "name": self.env._("Walk-in Customer"), "company_id": company.id})
            if not shop.core_product_id:
                shop.core_product_id = other.core_product_id or env["product.product"].create({
                    "name": self.env._("Core Deposit"), "type": "service", "list_price": 0, "purchase_ok": False, "company_id": company.id,
                    "invoice_policy": "delivery"})
            if not shop.damaged_location_id:
                shop.damaged_location_id = other.damaged_location_id or env["stock.location"].create({
                    "name": self.env._("Damaged Returns"), "usage": "internal", "company_id": company.id})
            if not shop.journal_ids:
                journals = env["account.journal"].search([("type", "in", ("cash", "bank")), ("company_id", "=", company.id)])
                shop.journal_ids = journals.filtered(lambda j: j.type == "cash")[:1] | journals.filtered(lambda j: j.type == "bank")[:1]

    @api.model
    def _get(self, company=None):
        """The shops of the company, making the first one when there is none."""
        company = company or self.env.company
        shops = self.search([("company_id", "=", company.id)])
        if not shops and not self.sudo().with_context(active_test=False).search_count([("company_id", "=", company.id)]):
            warehouse = self.env["stock.warehouse"].sudo().search([("company_id", "=", company.id)], limit=1)
            if warehouse:
                self.sudo().create({"name": company.name, "company_id": company.id, "warehouse_id": warehouse.id})
                shops = self.search([("company_id", "=", company.id)])
        return shops

    @api.model
    def _is_manager(self):
        return self.env.su or self.env.user.has_group("scidecs_spare_parts.group_parts_manager")

    @api.model
    def _need_seller(self):
        if not self.env.su and not self.env.user.has_group("scidecs_spare_parts.group_parts_seller"):
            raise AccessError(self.env._("You need the role Spare Parts: Counter for this."))

    def _pay_journal(self, journal_id):
        """The chosen payment button, or nothing."""
        self.ensure_one()
        if not journal_id:
            return self.env["account.journal"]
        journal = self.journal_ids.filtered(lambda j: j.id == int(journal_id))
        if not journal:
            raise UserError(self.env._("This way of paying is not set up for %s.", self.name))
        return journal
