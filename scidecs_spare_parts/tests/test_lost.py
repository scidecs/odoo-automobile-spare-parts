# -*- coding: utf-8 -*-
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import tagged

from .common import PartsCommon


@tagged("post_install", "-at_install")
class TestLost(PartsCommon):

    def lose(self, part=None, quantity=1, reason="reason_no_stock", **vals):
        return self.env["parts.lost"].browse(self.counter().log_lost(dict(
            {"product_id": part.id if part else 0, "quantity": quantity, "reason_id": self.env.ref("scidecs_spare_parts." + reason).id}, **vals), self.shop.id))

    def lines(self):
        self.env.flush_all()
        self.env.invalidate_all()
        reorder = self.env(user=self.boss)["parts.reorder"]
        reorder.action_open()
        return reorder.search([("shop_id", "=", self.shop.id)])

    def test_log(self):
        lost = self.lose(self.filter, 2, partner_id=self.customer.id, vehicle={"make_id": self.nova.id, "model_id": self.star.id, "year": 2015})
        self.assertEqual((lost.asked, lost.price, lost.value, lost.user_id, lost.vehicle, lost.partner_id), ("OF-5", 20, 40, self.seller, "Nova Star 2015", self.customer))
        typed = self.lose(asked="90915-YZZE1")
        self.assertEqual((typed.asked_key, typed.partner_id), ("90915YZZE1", self.env["res.partner"]))
        with self.assertRaises(ValidationError):
            self.lose(asked=" ")
        with self.assertRaises(AccessError):
            lost.with_user(self.seller).handled = True

    def test_lost_sales_reach_the_reorder_list(self):
        self.assertFalse(self.lines())
        self.lose(self.filter, 2)
        self.lose(self.filter, 1)
        line = self.lines()
        self.assertEqual((line.product_id, line.lost_count, line.lost_qty, line.quantity, line.cost), (self.filter, 2, 3, 3, 10))
        # Too expensive is no reason to buy more of them.
        self.lose(self.pads, 9, "reason_price")
        self.assertEqual(self.lines().product_id, self.filter)

    def test_minimum(self):
        place = self.pads.parts_place_ids
        place.write({"min_qty": 6, "max_qty": 10})
        line = self.lines()
        self.assertEqual((line.product_id, line.on_hand, line.quantity), (self.pads, 5, 5))
        self.lose(self.pads, 8)
        self.assertEqual(self.lines().quantity, 9)
        place.min_qty = 5
        self.env["parts.lost"].sudo().search([]).handled = True
        self.assertFalse(self.lines())
        with self.assertRaises(ValidationError):
            place.max_qty = 1

    def test_replaced_part_is_not_bought(self):
        self.lose(self.filter, 1)
        self.filter.product_tmpl_id.parts_replaced_by_id = self.oil.product_tmpl_id
        self.assertFalse(self.lines())

    def test_order(self):
        """With Odoo Purchase it becomes a draft order; without it the list says what to install."""
        self.lose(self.filter, 3)
        line = self.lines()
        if "purchase.order" not in self.env:
            with self.assertRaises(UserError):
                line.action_order()
            return
        boss = self.boss
        from ..models import compat
        boss.write({compat.OWN_GROUPS_FIELD: [(4, self.env.ref("purchase.group_purchase_user").id)]})
        with self.assertRaises(UserError):
            line.action_order()
        line.supplier_id = self.customer
        action = line.action_order()
        order = self.env["purchase.order"].search(action["domain"])
        self.assertEqual((order.state, order.partner_id, order.order_line.product_qty), ("draft", self.customer, 3))
        self.assertTrue(all(self.env["parts.lost"].search([]).mapped("handled")))
        self.assertFalse(self.lines())
        # A second request while the order is still a draft counts what is on it.
        self.lose(self.filter, 5)
        self.assertEqual((self.lines().requested, self.lines().quantity), (3, 2))

    def test_seller_has_no_reorder_list(self):
        with self.assertRaises(AccessError):
            self.env(user=self.seller)["parts.reorder"].action_open()
