# -*- coding: utf-8 -*-
from datetime import timedelta

from dateutil.relativedelta import relativedelta

from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError

from .compat import QTY_DIGITS, compare_qty, field_named, is_stocked, is_tracked, move_uom_field, refuse_values, without_defaults

PROTECTED = ("name", "state", "credit_ids", "picking_ids", "decided_by_id", "decided_on")
FIXED = ("order_id", "sale_line_id", "quantity", "kind", "settle", "goods", "journal_id", "with_core", "shop_id")


class PartsReturn(models.Model):
    _name = "parts.return"
    _description = "Return or warranty claim"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _order = "id desc"

    name = fields.Char(string="Number", readonly=True, copy=False, default="/")
    kind = fields.Selection([("return", "Return"), ("warranty", "Warranty Claim")], required=True, default="return", tracking=True)
    state = fields.Selection([("draft", "To Decide"), ("done", "Accepted"), ("refused", "Refused")], string="Status", default="draft", readonly=True,
                             copy=False, tracking=True)
    order_id = fields.Many2one("sale.order", string="Sale", required=True, domain="[('state', 'in', ('sale', 'done')), ('company_id', '=', company_id)]", index=True)
    sale_line_id = fields.Many2one(
        "sale.order.line", string="Part Sold", required=True, index=True,
        domain="[('order_id', '=', order_id), ('display_type', '=', False), ('parts_core_line_id', '=', False), ('product_id.type', '!=', 'service')]")
    product_id = fields.Many2one(related="sale_line_id.product_id", store=True, string="Part")
    partner_id = fields.Many2one(related="order_id.partner_id", store=True, string="Customer", index=True)
    shop_id = fields.Many2one("parts.shop", required=True, default=lambda self: self.env["parts.shop"]._get()[:1], domain="[('company_id', '=', company_id)]")
    company_id = fields.Many2one("res.company", required=True, default=lambda self: self.env.company, index=True)
    currency_id = fields.Many2one(related="company_id.currency_id")
    date = fields.Date(string="Came In On", required=True, default=fields.Date.context_today)
    quantity = fields.Float(default=1, required=True, digits=QTY_DIGITS)
    possible_qty = fields.Float(string="Can Come Back", compute="_compute_possible_qty", digits=QTY_DIGITS)
    reason = fields.Selection([("wrong", "Wrong Part"), ("not_needed", "Not Needed"), ("damaged", "Damaged"), ("faulty", "Failed in Use"), ("other", "Other")],
                              required=True, default="wrong")
    note = fields.Text(string="What Is Wrong")
    sold_on = fields.Date(compute="_compute_days", string="Sold On")
    last_day = fields.Date(compute="_compute_days", string="Last Day")
    late = fields.Boolean(compute="_compute_days")
    settle = fields.Selection([("credit", "Credit Note"), ("replace", "Same Part Again, Free")], string="Settle With", required=True, default="credit")
    goods = fields.Selection([("stock", "Back in Stock"), ("damaged", "To the Damaged Returns"), ("none", "Customer Keeps It")], string="The Part Goes",
                             required=True, default="stock")
    with_core = fields.Boolean(string="Give the Core Deposit Back Too", default=True)
    has_core = fields.Boolean(compute="_compute_has_core")
    journal_id = fields.Many2one("account.journal", string="Pay Out From", domain="[('type', 'in', ('cash', 'bank')), ('company_id', '=', company_id)]",
                                 help="Empty: the credit stays on the customer's account, or lowers an unpaid invoice.")
    credit_ids = fields.Many2many("account.move", string="Credit Notes", readonly=True, copy=False)
    picking_ids = fields.Many2many("stock.picking", string="Stock Transfers", readonly=True, copy=False)
    decided_by_id = fields.Many2one("res.users", string="Decided By", readonly=True, copy=False)
    decided_on = fields.Datetime(readonly=True, copy=False)
    supplier_id = fields.Many2one("res.partner", string="Supplier")
    supplier_state = fields.Selection([("sent", "Sent, Waiting"), ("accepted", "Supplier Accepted"), ("refused", "Supplier Refused")], string="Claim at the Supplier",
                                      tracking=True)
    supplier_sent_on = fields.Date(string="Sent On")
    supplier_amount = fields.Monetary(string="Got Back From the Supplier", help="For your own overview. Record the money or credit note in Invoicing.")

    @api.depends("sale_line_id", "state")
    def _compute_possible_qty(self):
        for claim in self:
            claim.possible_qty = claim.sale_line_id._parts_returnable() if claim.sale_line_id else 0

    @api.depends("order_id", "sale_line_id", "kind", "shop_id", "date")
    def _compute_days(self):
        for claim in self:
            claim.sold_on = claim.sale_line_id._parts_sold_on() if claim.sale_line_id else False
            claim.last_day = False
            if claim.sold_on and claim.sale_line_id:
                claim.last_day = (claim.sold_on + relativedelta(months=claim.product_id.parts_warranty_months) if claim.kind == "warranty"
                                  else claim.sold_on + timedelta(days=claim.shop_id.return_days))
            claim.late = bool(claim.last_day and claim.date and claim.date > claim.last_day)

    def _find_core(self):
        self.ensure_one()
        return self.env["parts.core"].sudo().search([("sale_line_id.parts_core_line_id", "=", self.sale_line_id.id), ("state", "=", "open")], limit=1)

    @api.depends("sale_line_id")
    def _compute_has_core(self):
        for claim in self:
            claim.has_core = bool(claim.sale_line_id and claim._find_core())

    @api.onchange("order_id")
    def _onchange_order_id(self):
        if self.order_id:
            self.company_id = self.order_id.company_id
            self.shop_id = self.order_id._parts_get_shop()
        if self.sale_line_id.order_id != self.order_id:
            lines = self.order_id.order_line.filtered(lambda l: not l.display_type and not l.parts_core_line_id and l.product_id.type != "service")
            self.sale_line_id = lines if len(lines) == 1 else False

    @api.onchange("kind")
    def _onchange_kind(self):
        self.reason = "faulty" if self.kind == "warranty" else "wrong"
        self.goods = "damaged" if self.kind == "warranty" else "stock"
        self.settle = "replace" if self.kind == "warranty" else "credit"

    @api.constrains("order_id", "sale_line_id", "quantity", "shop_id", "company_id", "journal_id")
    def _check_return(self):
        for claim in self:
            line = claim.sale_line_id
            if line.order_id != claim.order_id or line.display_type or line.parts_core_line_id:
                raise ValidationError(self.env._("Choose a part of %s.", claim.order_id.name))
            if claim.quantity <= 0:
                raise ValidationError(self.env._("The quantity must be more than zero."))
            if claim.order_id.company_id != claim.company_id or claim.shop_id.company_id != claim.company_id or (
                    claim.journal_id and claim.journal_id.company_id != claim.company_id):
                raise ValidationError(self.env._("The sale, the shop and the journal must belong to the same company."))

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.su:
            self = without_defaults(self, PROTECTED)
            for vals in vals_list:
                refuse_values(self, {k: v for k, v in vals.items() if not (k == "state" and v == "draft") and not (k == "name" and v == "/")}, PROTECTED)
        for vals in vals_list:
            if vals.get("name", "/") == "/":
                vals["name"] = self.env["ir.sequence"].sudo().next_by_code("parts.return") or "/"
        return super(PartsReturn, self).create(vals_list)

    def write(self, vals):
        if not self.env.su:
            refuse_values(self, vals, PROTECTED)
            if any(name in FIXED for name in vals) and any(claim.state != "draft" for claim in self):
                raise UserError(self.env._("This was already decided. Make a new return instead."))
        return super().write(vals)

    @api.ondelete(at_uninstall=False)
    def _unlink_open_only(self):
        if any(claim.state == "done" for claim in self):
            raise UserError(self.env._("An accepted return can't be deleted."))

    # ------------------------------------------------------------------ deciding
    def _check_decide(self):
        self.ensure_one()
        shops = self.env["parts.shop"]
        shops._need_seller()
        if self.state != "draft":
            raise UserError(self.env._("%s was already decided.", self.name))
        if shops._is_manager():
            return
        if self.kind == "warranty":
            raise AccessError(self.env._("A manager decides about warranty claims."))
        if fields.Date.context_today(self) > (self.last_day or fields.Date.context_today(self)) or self.late or not self.shop_id.return_days:
            raise AccessError(self.env._("The last day for a return was %s. A manager can still accept it.", self.last_day))
        if self.goods == "none":
            raise AccessError(self.env._("Only a manager can give credit without getting the part back."))

    def action_accept(self):
        for claim in self:
            claim._check_decide()
            claim.sudo().sale_line_id._parts_lock()
            if claim.state != "draft":
                raise UserError(self.env._("%s was already decided.", claim.name))
            line = claim.sale_line_id
            if compare_qty(self.env, claim.quantity, line._parts_returnable()) > 0:
                raise UserError(self.env._(
                    "%(part)s: %(count)s can come back. What was not delivered, not invoiced or already returned does not count.",
                    part=line.product_id.display_name, count="%g" % line._parts_returnable()))
            if is_tracked(line.product_id):
                raise UserError(self.env._("This part has lot or serial numbers. Use Return on its delivery in Inventory and Credit Note on its invoice."))
            journal = claim.shop_id._pay_journal(claim.journal_id.id) if claim.settle == "credit" else None
            vals = {"state": "done", "decided_by_id": self.env.uid, "decided_on": fields.Datetime.now()}
            pickings = claim._take_goods_back()
            if claim.settle == "credit":
                wanted = [(line, claim.quantity, claim.goods != "none")]
                core, core_qty = claim._find_core(), 0
                if core and claim.with_core:
                    # The deposit is for an old part the customer never gave: a new part that comes back ends it.
                    core_qty = min(core.open_qty, line._parts_pieces(claim.quantity))
                    wanted.append((core.sale_line_id, core_qty, True))
                credits = claim.order_id._parts_credit(wanted, "%s, %s" % (claim.name, claim.order_id.name), journal)
                vals["credit_ids"] = [(6, 0, credits.ids)]
                if core_qty:
                    core.write({"returned_qty": core.returned_qty + core_qty, "credit_ids": [(4, credit.id) for credit in credits]})
                    core._sync()
            else:
                pickings |= claim._send_replacement()
            vals["picking_ids"] = [(6, 0, pickings.ids)]
            claim.sudo().write(vals)

    def action_refuse(self):
        for claim in self:
            self.env["parts.shop"]._need_seller()
            if claim.state != "draft":
                raise UserError(self.env._("%s was already decided.", claim.name))
            if claim.kind == "warranty" and not self.env["parts.shop"]._is_manager():
                raise AccessError(self.env._("A manager decides about warranty claims."))
            if not (claim.note or "").strip():
                raise UserError(self.env._("Write down why, in What Is Wrong. The customer will ask."))
            claim.sudo().write({"state": "refused", "decided_by_id": self.env.uid, "decided_on": fields.Datetime.now()})

    # ------------------------------------------------------------------ stock
    def _transfer(self, picking_type, source, destination, extra):
        """One finished stock transfer of the returned quantity."""
        line = self.sudo().sale_line_id
        uom = line[field_named(self.env, "sale.order.line", "product_uom_id", "product_uom")]
        env = self.sudo().with_company(self.company_id).env
        move = dict({
            "product_id": line.product_id.id, "product_uom_qty": self.quantity, move_uom_field(self.env): uom.id,
            "location_id": source.id, "location_dest_id": destination.id, "company_id": self.company_id.id, "procure_method": "make_to_stock"}, **extra)
        if "name" in env["stock.move"]._fields:
            move["name"] = self.name
        picking = env["stock.picking"].create({
            "picking_type_id": picking_type.id, "partner_id": (self.order_id.partner_shipping_id or self.partner_id).id, "origin": "%s, %s" % (self.name, self.order_id.name),
            "location_id": source.id, "location_dest_id": destination.id, "company_id": self.company_id.id, "move_ids": [(0, 0, move)]})
        picking.action_confirm()
        for item in picking.move_ids:
            item.quantity = item.product_uom_qty
            item.picked = True
        picking.with_context(skip_backorder=True, skip_sms=True).button_validate()
        if picking.state != "done":
            raise UserError(self.env._("The stock transfer %s could not be finished. Check it in Inventory.", picking.name))
        return picking

    def _take_goods_back(self):
        self.ensure_one()
        if self.goods == "none":
            return self.env["stock.picking"].sudo()
        shop, line = self.shop_id.sudo(), self.sudo().sale_line_id
        out = line.move_ids.filtered(lambda m: m.state == "done" and m.location_dest_id.usage == "customer").sorted("id")[-1:]
        if not out:
            raise UserError(self.env._("No delivery was found for %s.", line.product_id.display_name))
        place = shop.damaged_location_id if self.goods == "damaged" else shop.warehouse_id.lot_stock_id
        credit = self.settle == "credit"
        return self._transfer(shop.warehouse_id.in_type_id, out.location_dest_id, place, {
            "origin_returned_move_id": out.id, "to_refund": credit, "sale_line_id": line.id if credit else False})

    def _send_replacement(self):
        self.ensure_one()
        shop, product = self.shop_id.sudo(), self.sudo().product_id
        warehouse = shop.warehouse_id
        free = product.with_context(warehouse=warehouse.id, warehouse_id=warehouse.id).free_qty
        needed = self.sudo().sale_line_id._parts_pieces(self.quantity)
        if is_stocked(product) and compare_qty(self.env, free, needed) < 0:
            raise UserError(self.env._("Only %(count)s of %(part)s are in stock. Give a credit note, or wait for the next delivery.",
                                       count="%g" % free, part=product.display_name))
        customer = self.order_id.partner_shipping_id.with_company(self.company_id).property_stock_customer
        return self._transfer(warehouse.out_type_id, warehouse.lot_stock_id, customer, {})
