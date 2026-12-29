# -*- coding: utf-8 -*-
import math
from datetime import timedelta

from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError

from .compat import QTY_DIGITS, field_named, in_warehouse, is_stocked


class PartsReorder(models.Model):
    """Made new each time the list is opened: what is below its minimum, and what was asked for and not there."""
    _name = "parts.reorder"
    _description = "Reorder list"
    _order = "supplier_id, lost_count desc, id"

    shop_id = fields.Many2one("parts.shop", required=True, readonly=True, ondelete="cascade", index=True)
    company_id = fields.Many2one(related="shop_id.company_id", store=True, index=True)
    currency_id = fields.Many2one(related="company_id.currency_id")
    product_id = fields.Many2one("product.product", string="Part", required=True, readonly=True, ondelete="cascade")
    on_hand = fields.Float(readonly=True, digits=QTY_DIGITS)
    forecast = fields.Float(readonly=True, digits=QTY_DIGITS, help="On hand, plus what is on the way, less what is promised.")
    requested = fields.Float(string="On Open Requests", readonly=True, digits=QTY_DIGITS, help="On draft purchase orders.")
    min_qty = fields.Float(string="Minimum", readonly=True, digits=QTY_DIGITS)
    max_qty = fields.Float(string="Order Up To", readonly=True, digits=QTY_DIGITS)
    lost_count = fields.Integer(string="Requests", readonly=True)
    lost_qty = fields.Float(string="Quantity Lost", readonly=True, digits=QTY_DIGITS)
    quantity = fields.Float(string="To Order", digits=QTY_DIGITS)
    supplier_id = fields.Many2one("res.partner", string="Supplier")
    cost = fields.Float(string="Cost Each", readonly=True, digits="Product Price")
    amount = fields.Monetary(compute="_compute_amount", string="Cost")

    @api.depends("quantity", "cost")
    def _compute_amount(self):
        for line in self:
            line.amount = line.quantity * line.cost

    def by_supplier(self):
        """The lines in one group for each supplier, those without one last. Used by the printed list."""
        return [self.filtered(lambda l: l.supplier_id == supplier) for supplier in self.supplier_id] + [self.filtered(lambda l: not l.supplier_id)]

    @api.model
    def _requested(self, shop, products):
        """Quantities on purchase orders that are not confirmed yet; the forecast does not know them."""
        if "purchase.order.line" not in self.env or not products:
            return {}
        lines = self.env["purchase.order.line"].sudo().search([
            ("product_id", "in", products.ids), ("company_id", "=", shop.company_id.id), ("order_id.state", "in", ("draft", "sent", "to approve"))])
        out = {}
        for line in lines:
            type_field = "picking_type_id" if "picking_type_id" in line.order_id._fields else None
            if type_field and line.order_id[type_field].warehouse_id and line.order_id[type_field].warehouse_id != shop.warehouse_id:
                continue
            uom = line[field_named(self.env, "purchase.order.line", "product_uom", "product_uom_id", "uom_id")]
            out[line.product_id.id] = out.get(line.product_id.id, 0) + uom._compute_quantity(line.product_qty, line.product_id.uom_id)
        return out

    @api.model
    def _build(self, shop):
        """The lines for one shop, worked out from stock, minimum and lost sales."""
        since = fields.Datetime.now() - timedelta(days=shop.lost_days)
        lost = {}
        for item in self.env["parts.lost"].search([("shop_id", "=", shop.id), ("product_id", "!=", False), ("handled", "=", False), ("date", ">=", since),
                                                   ("reason_id.reorder", "=", True)]):
            count, quantity = lost.get(item.product_id.id, (0, 0))
            lost[item.product_id.id] = (count + 1, quantity + item.quantity)
        places = {place.product_id.id: place for place in self.env["parts.place"].search([("shop_id", "=", shop.id), "|", ("min_qty", ">", 0), ("product_id", "in", list(lost))])}
        products = self.env["product.product"].search([("id", "in", list(set(lost) | set(places))), ("purchase_ok", "=", True)]).with_company(shop.company_id)
        requested = self._requested(shop, products)
        vals = []
        for product in in_warehouse(products, shop.warehouse_id):
            if not is_stocked(product):
                continue
            place = places.get(product.id)
            low, high = (place.min_qty, max(place.max_qty, place.min_qty)) if place else (0, 0)
            count, asked = lost.get(product.id, (0, 0))
            coming = product.virtual_available + requested.get(product.id, 0)
            need = high - coming if coming < low else 0
            if asked:
                need = max(need, asked + low - coming)
            if need <= 0:
                continue
            successor = product.product_tmpl_id.parts_replaced_by_id
            seller = product.sudo().seller_ids.filtered(lambda s: s.company_id in (self.env["res.company"], shop.company_id) and (not s.product_id or s.product_id == product))[:1]
            if successor:
                continue  # it is not bought any more; the part that replaces it has its own line
            least = 0
            if seller:  # the supplier's smallest order may be in dozens or boxes
                unit = seller[field_named(self.env, "product.supplierinfo", "uom_id", "product_uom_id", "product_uom")]
                least = unit._compute_quantity(seller.min_qty, product.uom_id, rounding_method="UP") if unit else seller.min_qty
            vals.append({
                "shop_id": shop.id, "product_id": product.id, "on_hand": product.qty_available, "forecast": product.virtual_available,
                "requested": requested.get(product.id, 0), "min_qty": low, "max_qty": high, "lost_count": count, "lost_qty": asked,
                "quantity": max(math.ceil(round(need, 4)), least), "supplier_id": seller.partner_id.id, "cost": product.standard_price})
        return vals

    @api.model
    def _need_manager(self):
        if not self.env["parts.shop"]._is_manager():
            raise AccessError(self.env._("Only a spare parts manager can use the reorder list."))

    @api.model
    def _refresh(self):
        self._need_manager()
        shops = self.env["parts.shop"].search([("company_id", "in", self.env.companies.ids)])
        self.search([("shop_id", "in", shops.ids)]).sudo().unlink()
        for shop in shops:
            self.sudo().create(self._build(shop))

    @api.model
    def action_open(self):
        self._refresh()
        return self.env["ir.actions.act_window"]._for_xml_id("scidecs_spare_parts.action_parts_reorder")

    def action_order(self):
        """One draft purchase order for each shop and supplier. Needs Odoo Purchase and the right to use it."""
        self._need_manager()
        if "purchase.order" not in self.env:
            raise UserError(self.env._("Install Odoo Purchase to make purchase orders from here. You can print or export this list without it."))
        lines = self.filtered(lambda l: l.quantity > 0)
        missing = lines.filtered(lambda l: not l.supplier_id)
        if missing:
            raise UserError(self.env._("Choose a supplier for: %s", ", ".join(missing[:10].product_id.mapped("display_name"))))
        if not lines:
            raise UserError(self.env._("Select lines with a quantity to order."))
        orders = self.env["purchase.order"]
        unit = field_named(self.env, "purchase.order.line", "product_uom_id", "product_uom", "uom_id")
        for shop in lines.shop_id:
            for supplier in lines.filtered(lambda l: l.shop_id == shop).supplier_id:
                vals = {"partner_id": supplier.id, "company_id": shop.company_id.id, "origin": self.env._("Reorder list, %s", shop.name)}
                if "picking_type_id" in orders._fields:
                    vals["picking_type_id"] = shop.warehouse_id.in_type_id.id
                order = orders.with_company(shop.company_id).create(vals)
                mine = lines.filtered(lambda l: l.shop_id == shop and l.supplier_id == supplier)
                self.env["purchase.order.line"].with_company(shop.company_id).create(
                    [{"order_id": order.id, "product_id": line.product_id.id, "product_qty": line.quantity, unit: line.product_id.uom_id.id} for line in mine])
                self.env["parts.lost"].sudo().search([("shop_id", "=", shop.id), ("product_id", "in", mine.product_id.ids), ("handled", "=", False)]).write({"handled": True})
                orders |= order
        lines.sudo().unlink()
        return {"type": "ir.actions.act_window", "name": self.env._("Purchase Orders"), "res_model": "purchase.order", "domain": [("id", "in", orders.ids)],
                "view_mode": "list,form", "views": [(False, "list"), (False, "form")]}
