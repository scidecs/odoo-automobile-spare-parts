# -*- coding: utf-8 -*-
from odoo import api, fields, models
from odoo.exceptions import UserError
from odoo.tools import float_is_zero

from .compat import ODOO_MAJOR, compare_qty, invoice_policy, is_tracked, line_uom, move_uom_field, sql_constraints


class SaleOrder(models.Model):
    _inherit = "sale.order"

    parts_shop_id = fields.Many2one("parts.shop", string="Parts Shop", index="btree_not_null", copy=False, readonly=True)
    parts_vehicle = fields.Char(string="Vehicle")
    # One press of a button makes one order, also when the answer got lost and the counter sends it again.
    parts_token = fields.Char(copy=False, readonly=True)
    parts_cart = fields.Char(copy=False, readonly=True, help="Fingerprint of the list the counter sent.")
    parts_core_ids = fields.One2many("parts.core", "order_id", string="Core Deposits")
    parts_return_ids = fields.One2many("parts.return", "order_id", string="Returns and Claims")
    parts_core_count = fields.Integer(compute="_compute_parts_counts")
    parts_return_count = fields.Integer(compute="_compute_parts_counts")
    parts_core_missing = fields.Boolean(compute="_compute_parts_core_missing")

    sql_constraints(locals(), ("parts_token_uniq", "UNIQUE(parts_token)", "This sale was already saved."))

    @api.depends("parts_core_ids", "parts_return_ids")
    def _compute_parts_counts(self):
        for order in self:
            order.parts_core_count = len(order.sudo().parts_core_ids)
            order.parts_return_count = len(order.sudo().parts_return_ids)

    @api.depends("order_line.product_id", "order_line.parts_core_line_id", "state")
    def _compute_parts_core_missing(self):
        for order in self:
            order.parts_core_missing = order.state in ("draft", "sent") and bool(order._parts_lines_without_core())

    def _parts_lines_without_core(self):
        have = self.order_line.parts_core_line_id
        return self.order_line.filtered(lambda line: line.product_id.parts_core_amount > 0 and line not in have and line.product_uom_qty > 0)

    def _parts_get_shop(self):
        """The shop of the order, or the one of its warehouse."""
        self.ensure_one()
        shops = self.env["parts.shop"]._get(self.company_id)
        return self.parts_shop_id or shops.filtered(lambda s: s.warehouse_id == self.warehouse_id)[:1] or shops[:1]

    def action_parts_add_cores(self):
        """Deposit lines for an order that was not made at the counter."""
        for order in self:
            if order.state not in ("draft", "sent"):
                raise UserError(self.env._("Deposits can only be added to a quotation."))
            shop = order._parts_get_shop()
            order.write({"order_line": [(0, 0, dict(order._parts_core_vals(line.product_id, line._parts_pieces(), shop), parts_core_line_id=line.id))
                                        for line in order._parts_lines_without_core()]})

    def _parts_core_vals(self, product, quantity, shop):
        """A deposit is per piece, in the currency of the order."""
        amount = product.currency_id._convert(product.parts_core_amount, self.currency_id or shop.company_id.currency_id, shop.company_id, fields.Date.context_today(self))
        return {"product_id": shop.sudo().core_product_id.id, "product_uom_qty": quantity, "price_unit": amount, "discount": 0,
                "name": self.env._("Core deposit: %s", product.display_name)}

    def copy(self, default=None):
        """A copied order keeps its deposits, tied to the copied parts."""
        orders = super().copy(default)
        for order, new in zip(self, orders):
            free = new.order_line.filtered(lambda l: not l.display_type)
            for deposit in order.order_line.filtered("parts_core_line_id"):
                part = deposit.parts_core_line_id
                twin = free.filtered(lambda l: l.product_id == deposit.product_id and l.name == deposit.name)[:1]
                new_part = (free - twin).filtered(lambda l: l.product_id == part.product_id and l.product_uom_qty == part.product_uom_qty)[:1]
                if twin and new_part:
                    twin.parts_core_line_id = new_part
                    free -= twin | new_part
        return orders

    def _action_confirm(self):
        result = super()._action_confirm()
        for order in self:
            deposits = order.order_line.filtered("parts_core_line_id")
            if deposits:
                shop = order._parts_get_shop()
                active = order.sudo().parts_core_ids.filtered(lambda core: not core.cancelled).sale_line_id
                self.env["parts.core"].sudo().create([{"sale_line_id": line.id, "shop_id": shop.id} for line in deposits - active])
                order.sudo().parts_core_ids._sync()
        return result

    def _action_cancel(self):
        result = super()._action_cancel()
        self.sudo().parts_core_ids.filtered(lambda core: not core.returned_qty).write({"cancelled": True})
        return result

    # ------------------------------------------------------------------ the counter's own steps
    def _parts_hand_over(self, everything=False):
        """Validate the delivery of what is in stock, or of everything when the customer takes it all along.

        Returns True when nothing is left to deliver. Warehouses that pick and pack first, and parts with lot or serial
        numbers, are left to Odoo's own delivery screens.
        """
        self.ensure_one()
        order = self.sudo()
        if order.warehouse_id.delivery_steps == "ship_only":
            for picking in order.picking_ids.filtered(lambda p: p.state not in ("done", "cancel") and p.picking_type_id.code == "outgoing"):
                moves = picking.move_ids.filtered(lambda m: m.state not in ("done", "cancel"))
                if any(is_tracked(move.product_id) for move in moves):
                    continue
                picking.action_assign()
                for move in moves:
                    if everything:
                        move.quantity = move.product_uom_qty
                    move.picked = compare_qty(self.env, move.quantity, 0) > 0
                if any(move.picked for move in moves):
                    picking.with_context(skip_backorder=True, skip_sms=True, skip_expired=True).button_validate()
        return all(picking.state in ("done", "cancel") for picking in order.picking_ids)

    def _parts_invoice(self):
        """A posted invoice of what may be invoiced now, or nothing."""
        self.ensure_one()
        if not any(line.qty_to_invoice > 0 for line in self.order_line):
            return self.env["account.move"]
        invoices = self._create_invoices()
        invoices.sudo().action_post()
        return invoices

    def _parts_pay(self, moves, journal):
        """Register the whole open amount of invoices or credit notes in a cash or bank journal."""
        for move in moves.sudo():
            if move.state != "posted" or float_is_zero(move.amount_residual, precision_rounding=move.currency_id.rounding):
                continue
            # The amount is given, because Odoo proposes only the first instalment when the customer has payment terms.
            self.env["account.payment.register"].sudo().with_company(move.company_id).with_context(
                active_model="account.move", active_ids=move.ids, parts_counter_payment=True).create({
                    "journal_id": journal.id, "currency_id": move.currency_id.id, "amount": move.amount_residual})._create_payments()

    # ------------------------------------------------------------------ credit notes
    def _parts_credit(self, wanted, reason, journal=None):
        """Posted credit notes for ``[(sale line, quantity, goods came back)]``, one for each invoice they were on.

        The credit note takes prices, discounts and taxes from the invoice itself.
        """
        self.ensure_one()
        order = self.sudo()
        per_invoice = {}
        for line, quantity, came_back in wanted:
            left = quantity
            for item in line._parts_invoice_lines():
                part = min(left, item._parts_open_quantity())
                if part > 0:
                    per_invoice.setdefault(item.move_id, []).append((item, part, came_back))
                    left -= part
            if compare_qty(self.env, left, 0) > 0:
                raise UserError(self.env._("%(part)s: only %(count)s can be credited, because no more is on a posted invoice.",
                                           part=line.product_id.display_name, count="%g" % (quantity - left)))
        credits = self.env["account.move"].sudo()
        for invoice, items in per_invoice.items():
            chosen = {item: (part, came_back) for item, part, came_back in items}
            originals = invoice.invoice_line_ids.sorted(lambda i: (i.sequence, i.id))
            credit = invoice.with_company(invoice.company_id)._reverse_moves([{
                "ref": reason, "date": fields.Date.context_today(self), "invoice_date": fields.Date.context_today(self),
                "invoice_payment_term_id": False, "invoice_user_id": self.env.uid}])
            copies = credit.invoice_line_ids.sorted(lambda i: (i.sequence, i.id))
            if len(copies) != len(originals):
                raise UserError(self.env._("Make this credit note from the invoice %s in Odoo.", invoice.name))
            commands = []
            for original, copy in zip(originals, copies):
                if original not in chosen:
                    commands.append((2, copy.id))
                    continue
                part, came_back = chosen[original]
                vals = {"quantity": part, "parts_origin_line_id": original.id}
                sale_line = original.sale_line_ids[:1]
                # Lines invoiced by order, or credited without the goods, would otherwise be offered for invoicing again.
                if not came_back or invoice_policy(sale_line) != "delivery":
                    vals["sale_line_ids"] = [(5,)]
                commands.append((1, copy.id, vals))
            credit.write({"invoice_line_ids": commands})
            # With Odoo's full accounting, a paid invoice can stay open in the books until the bank statement comes.
            settled = invoice.payment_state in ("in_payment", "paid")
            credit.action_post()
            if settled:  # up to Odoo 19, posting sets the credit note against that invoice, and the customer would get nothing
                credit.line_ids.filtered(lambda l: l.account_id.account_type == "asset_receivable").remove_move_reconcile()
            open_lines = (invoice | credit).line_ids.filtered(
                lambda l: l.account_id.account_type == "asset_receivable" and not l.reconciled)
            if not settled and invoice.amount_residual and credit.amount_residual:
                open_lines.reconcile()
            credits |= credit
        if journal:
            self._parts_pay(credits, journal)
        return credits

    # ------------------------------------------------------------------ screens
    def _parts_open(self, model, name, records):
        action = {"type": "ir.actions.act_window", "name": name, "res_model": model, "domain": [("order_id", "=", self.id)],
                  "context": {"default_order_id": self.id}, "view_mode": "list,form", "views": [(False, "list"), (False, "form")]}
        if len(records) == 1:
            action.update({"res_id": records.id, "view_mode": "form", "views": [(False, "form")]})
        return action

    def action_parts_cores(self):
        self.ensure_one()
        return self._parts_open("parts.core", self.env._("Core Deposits"), self.parts_core_ids)

    def action_parts_returns(self):
        self.ensure_one()
        return self._parts_open("parts.return", self.env._("Returns and Claims"), self.parts_return_ids)

    def action_parts_new_return(self):
        self.ensure_one()
        return {"type": "ir.actions.act_window", "name": self.env._("Return or Claim"), "res_model": "parts.return", "view_mode": "form",
                "views": [(False, "form")], "context": {"default_order_id": self.id}}


class SaleOrderLine(models.Model):
    _inherit = "sale.order.line"

    parts_core_line_id = fields.Many2one("sale.order.line", string="Deposit For", index="btree_not_null", ondelete="cascade", copy=False)

    @api.constrains("parts_core_line_id", "order_id", "product_id")
    def _check_parts_core_line(self):
        deposits = self.env["parts.shop"].sudo().with_context(active_test=False).search([]).core_product_id if self.parts_core_line_id else None
        for line in self:
            if line.parts_core_line_id and line.parts_core_line_id.order_id != line.order_id:
                raise UserError(self.env._("A deposit belongs to a part on the same order."))
            if line.parts_core_line_id and (line.product_id not in deposits or line.parts_core_line_id.parts_core_line_id):
                raise UserError(self.env._("Only the deposit product of a shop can be a deposit."))

    def _parts_pieces(self, quantity=None):
        """A quantity of this line in the unit the part is kept in. Deposits are per piece."""
        self.ensure_one()
        quantity = self.product_uom_qty if quantity is None else quantity
        unit, own = line_uom(self), self.product_id.uom_id
        return unit._compute_quantity(quantity, own, rounding_method="HALF-UP") if unit and own and unit != own else quantity

    def _parts_sold_on(self):
        """The day the last invoice was posted, or the day of the order. Sellers can change an order, but not an invoice."""
        self.ensure_one()
        days = [day for day in self._parts_invoice_lines().move_id.mapped("invoice_date") if day]
        ordered = self.order_id.date_order
        return max(days) if days else fields.Datetime.context_timestamp(self, ordered).date() if ordered else False

    def write(self, vals):
        result = super().write(vals)
        if "product_uom_qty" in vals or "product_uom_id" in vals or "product_uom" in vals:
            for deposit in self.search([("parts_core_line_id", "in", self.ids)]):
                pieces = deposit.parts_core_line_id._parts_pieces()
                if compare_qty(self.env, deposit.product_uom_qty, pieces):
                    deposit.product_uom_qty = pieces
            self.env["parts.core"].sudo().search([("sale_line_id", "in", self.ids)])._sync()
        return result

    def _parts_shipped(self):
        """What left the shop for this line, returns not taken off. Lines without stock moves count as handed over."""
        self.ensure_one()
        line = self.sudo()
        moves = line.move_ids.filtered(lambda m: m.state == "done" and m.location_dest_id.usage == "customer" and m.location_id.usage != "customer")
        if not line.move_ids and line.product_id.type == "service":
            return line.product_uom_qty
        uom = line_uom(line)
        return sum(move[move_uom_field(self.env)]._compute_quantity(move.quantity, uom, rounding_method="HALF-UP") for move in moves)

    def _parts_invoice_lines(self):
        """Posted customer invoice lines, oldest first."""
        return self.sudo().invoice_lines.filtered(lambda i: i.move_id.state == "posted" and i.move_id.move_type == "out_invoice").sorted("id")

    def _parts_returnable(self):
        """How many can still come back: delivered, not returned yet, and still on an invoice."""
        self.ensure_one()
        return max(0, min(self.qty_delivered, sum(item._parts_open_quantity() for item in self._parts_invoice_lines())))

    def _parts_lock(self):
        """Two people pressing at the same time wait for each other here."""
        self.env.cr.execute("SELECT id FROM sale_order_line WHERE id = ANY(%s) ORDER BY id FOR UPDATE", [self.ids])
        self.env.invalidate_all()


class AccountMoveLine(models.Model):
    _inherit = "account.move.line"

    parts_origin_line_id = fields.Many2one("account.move.line", string="Credited Invoice Line", index="btree_not_null", copy=False, readonly=True)

    def _parts_open_quantity(self):
        """Quantity of a customer invoice line that no posted credit note has taken back, ours or one made in Odoo."""
        self.ensure_one()
        credits = self.sudo().search([("move_id.move_type", "=", "out_refund"), ("parent_state", "=", "posted"), ("display_type", "=", "product"),
                                      "|", ("parts_origin_line_id", "=", self.id), "&", ("parts_origin_line_id", "=", False),
                                      ("move_id.reversed_entry_id", "=", self.move_id.id)])
        mine = credits.filtered(lambda c: c.parts_origin_line_id == self or (c.product_id == self.product_id and (
            not c.sale_line_ids or c.sale_line_ids & self.sale_line_ids)))
        return max(0, self.quantity - sum(mine.mapped("quantity")))


class AccountPayment(models.Model):
    _inherit = "account.payment"

    @api.model_create_multi
    def create(self, vals_list):
        payments = super().create(vals_list)
        if self.env.context.get("parts_counter_payment") and ODOO_MAJOR >= 18:
            # With Odoo's full accounting a payment may come without a journal entry, and the invoice would still look unpaid.
            for payment in payments.filtered(lambda p: not p.outstanding_account_id):
                payment.outstanding_account_id = payment._get_outstanding_account(payment.payment_type)
        return payments


class StockMove(models.Model):
    _inherit = "stock.move"

    def _action_done(self, cancel_backorder=False):
        moves = super()._action_done(cancel_backorder=cancel_backorder)
        lines = moves.sudo().sale_line_id
        if lines:
            self.env["parts.core"].sudo().search([("sale_line_id.parts_core_line_id", "in", lines.ids)])._sync()
        return moves
