# -*- coding: utf-8 -*-
from odoo.exceptions import AccessError, UserError
from odoo.tests import tagged

from ..models import compat
from .common import PartsCommon


@tagged("post_install", "-at_install")
class TestAccess(PartsCommon):

    def test_plain_user(self):
        """A user without a role keeps using Odoo as before and gets nothing of the counter."""
        env = self.env(user=self.plain)
        for call in (lambda: env["parts.counter"].get_data(), lambda: env["parts.counter"].find_parts("bp1001"), lambda: env["parts.counter"].save({}, "sell"),
                     lambda: env["parts.lost"].search([]), lambda: env["parts.core"].search([]), lambda: env["parts.return"].search([]),
                     lambda: env["parts.reorder"].search([]), lambda: env["parts.import"].create({}), lambda: env["parts.make"].create({"name": "X"})):
            with self.assertRaises(AccessError):
                call()
        self.assertEqual(env["product.product"].search([("default_code", "=", "BP-1001")]).name, "Brake Pads")

    def test_product_manager_without_a_role(self):
        """Someone who looks after products in general can still make, change and copy them."""
        group = "product.group_product_manager" if self.env.ref("product.group_product_manager", raise_if_not_found=False) else "sales_team.group_sale_manager"
        user = self._user("parts_products", "base.group_user,%s" % group)
        part = self.pads.product_tmpl_id.with_user(user)
        part.write({"name": "Brake Pads Two", "list_price": 101})
        self.assertTrue(part.copy())
        self.assertTrue(self.env(user=user)["product.template"].create({"name": "Chair"}))

    def test_salesperson_without_a_role(self):
        """Orders of people who only use Odoo Sales work as before, also for parts with a deposit."""
        user = self._user("parts_sales", "sales_team.group_sale_salesman")
        order = self.env(user=user)["sale.order"].create({"partner_id": self.customer.id, "order_line": [(0, 0, {"product_id": self.starter.id, "product_uom_qty": 1})]})
        order.action_parts_add_cores()
        order.action_confirm()
        order.read(["parts_core_count", "parts_return_count", "parts_core_missing"])
        order.order_line[0].product_uom_qty = 2
        self.assertEqual(order.state, "sale")

    def test_seller(self):
        env = self.env(user=self.seller)
        for model, vals in (("parts.make", {"name": "X"}), ("parts.number", {"name": "X", "product_tmpl_id": self.pads.product_tmpl_id.id}),
                            ("parts.place", {"product_id": self.oil.id, "shop_id": self.shop.id}), ("parts.shop", {"name": "X"}), ("product.product", {"name": "X"})):
            with self.assertRaises(AccessError):
                env[model].create(vals)
        with self.assertRaises(AccessError):
            self.shop.with_user(self.seller).max_discount = 100
        with self.assertRaises(AccessError):
            env["parts.reorder"].search([])

    def test_whole_day_of_a_seller(self):
        """With counter rights only: look, quote, sell, deposit back, return, lost sale."""
        counter = self.counter()
        data = counter.get_data()
        self.assertEqual((data["shop_id"], data["manager"], data["max_discount"], data["has_parts"]), (self.shop.id, False, 10, True))
        self.assertEqual(len(counter.get_models(self.nova.id)), 2)
        order = self.sell((self.starter, 2), (self.pads, 1), journal_id=self.cash.id)
        self.env(user=self.seller)["parts.core.back"].with_context(default_core_id=order.parts_core_ids.id).create({"journal_id": self.cash.id, "quantity": 1}).action_confirm()
        self.claim(order, self.pads, journal_id=self.cash.id).action_accept()
        counter.log_lost({"asked": "XYZ", "reason_id": data["reasons"][0]["id"]})
        self.assertEqual(self.counter().get_data()["cores"], 1)

    def test_companies_are_separate(self):
        other = self.env["res.company"].create({"name": "Second Parts Shop"})
        self.env.user.write({"company_ids": [(4, other.id)]})
        shop = self.env["parts.shop"].with_company(other)._get(other)
        self.assertEqual((len(shop), shop.company_id), (1, other))
        self.assertNotEqual(shop.walkin_partner_id, self.shop.walkin_partner_id)
        theirs = self.env["product.product"].create(dict(compat.storable_values(self.env), name="Their Part", default_code="TH-1", company_id=other.id,
                                                         parts_number_ids=[(0, 0, {"name": "04465-0K240"})]))
        reason = self.env.ref("scidecs_spare_parts.reason_no_stock")
        self.env["parts.lost"].create({"shop_id": shop.id, "asked": "X", "reason_id": reason.id})
        # A part of the other company is neither found nor offered as an alternative.
        self.assertFalse(self.find("th1")["items"])
        found = self.find("0k240")
        self.assertEqual(sorted(self.codes), ["BP-1001", "CH-77"])
        self.assertNotIn("TH-1", [o["code"] for item in found["items"] for o in item["instead"]])
        env = self.env(user=self.boss)
        self.assertEqual(env["parts.shop"].search([]), self.shop)
        self.assertFalse(env["parts.lost"].search([]))
        with self.assertRaises(UserError):
            env["parts.counter"].find_parts("bp1001", {}, False, False, shop.id)
        with self.assertRaises(UserError):
            self.sell((theirs, 1))
        stranger = self.env["res.partner"].create({"name": "Elsewhere", "company_id": other.id})
        with self.assertRaises(UserError):
            self.sell((self.pads, 1), partner_id=stranger.id)

    def test_works_in_the_second_company(self):
        """Shared parts, own stock, prices of its own and its own books."""
        other = self.setup_other_company(name="North Parts")["company"] if hasattr(self, "setup_other_company") else self.setup_company_data("North Parts")["company"]
        self.env.user.write({"company_ids": [(4, other.id)]})
        shop = self.env["parts.shop"].with_company(other)._get(other)
        user = self._user("parts_north", "scidecs_spare_parts.group_parts_seller")
        user.write({"company_ids": [(6, 0, other.ids)], "company_id": other.id})
        self._stock(self.pads, 2, shop)
        counter = self.counter(user)
        self.assertEqual(counter.find_parts("bp1001")["items"][0]["free"], 2)
        done = counter.save({"lines": [{"product_id": self.pads.id, "quantity": 1}], "journal_id": shop.journal_ids[:1].id}, "sell")
        order = self.env["sale.order"].browse(done["id"])
        self.assertEqual((order.company_id, order.invoice_ids.company_id, done["to_pay"]), (other, other, 0))
        self.assertEqual(self.on_hand(self.pads), 5)

    def test_prices_are_not_open_to_defaults(self):
        """A value smuggled into the context changes nothing the app sets."""
        env = self.env(user=self.seller, context=dict(self.env.context, default_handled=True, default_user_id=self.boss.id))
        lost = env["parts.lost"].create({"shop_id": self.shop.id, "asked": "X", "reason_id": self.env.ref("scidecs_spare_parts.reason_no_stock").id})
        self.assertEqual((lost.handled, lost.user_id), (False, self.seller))
