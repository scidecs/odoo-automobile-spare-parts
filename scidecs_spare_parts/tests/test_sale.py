# -*- coding: utf-8 -*-
from odoo.exceptions import AccessError, UserError
from odoo.tests import tagged

from .common import PartsCommon


@tagged("post_install", "-at_install")
class TestSale(PartsCommon):

    def test_quote_saves_nothing(self):
        orders = self.env["sale.order"].search_count([])
        got = self.counter().quote(self.cart((self.pads, 2, 10), (self.starter, 1)), self.shop.id)
        self.assertEqual((got["untaxed"], got["tax"], got["total"], got["cores"]), (430, 43, 473, 50))
        self.assertEqual([line["amount"] for line in got["lines"]], [180, 200])
        self.assertFalse(got["short"])
        self.assertEqual(self.env["sale.order"].search_count([]), orders)

    def test_sell_with_cash(self):
        order = self.sell((self.pads, 2, 10), journal_id=self.cash.id, vehicle={"make_id": self.nova.id, "model_id": self.comet.id, "year": 2016})
        invoice = order.invoice_ids
        self.assertEqual((order.state, order.parts_vehicle, order.user_id), ("sale", "Nova Comet 2016", self.seller))
        self.assertEqual((invoice.state, invoice.amount_total, invoice.amount_residual), ("posted", 198, 0))
        self.assertEqual(self.on_hand(self.pads), 3)
        self.assertEqual((self.summary["to_pay"], self.summary["waiting"], self.summary["quotation"]), (0, False, False))
        self.assertTrue(self.counter().print_invoice(order.id))

    def test_sell_on_account(self):
        order = self.sell((self.pads, 1))
        self.assertEqual((order.invoice_ids.payment_state, self.summary["to_pay"]), ("not_paid", 110))

    def test_same_sale_twice(self):
        """The counter sends a sale again when the answer got lost: it stays one sale."""
        first = self.sell((self.pads, 1), token="abc")
        self.assertEqual(self.sell((self.pads, 1), token="abc"), first)
        self.assertEqual(self.on_hand(self.pads), 4)

    def test_quotation(self):
        order = self.sell((self.pads, 1), mode="quote")
        self.assertEqual((order.state, self.summary["quotation"], self.on_hand(self.pads)), ("draft", True, 5))
        self.assertFalse(order.picking_ids or order.invoice_ids)
        with self.assertRaises(UserError):
            self.counter().print_invoice(order.id)

    def test_too_few(self):
        """What is there goes along and is invoiced, the rest waits."""
        self.assertEqual(self.counter().quote(self.cart((self.pads, 7)), self.shop.id)["short"][0]["free"], 5)
        order = self.sell((self.pads, 7), journal_id=self.cash.id)
        self.assertEqual((order.order_line.qty_delivered, order.invoice_ids.amount_untaxed, self.summary["waiting"], self.on_hand(self.pads)), (5, 500, True, 0))

    def test_nothing_there(self):
        order = self.sell((self.filter, 1), journal_id=self.cash.id)
        self.assertEqual((order.state, order.order_line.qty_delivered, self.summary["waiting"], self.summary["to_pay"]), ("sale", 0, True, 0))
        self.assertFalse(order.invoice_ids)

    def test_takes_everything(self):
        order = self.sell((self.pads, 7), everything=True)
        self.assertEqual((order.order_line.qty_delivered, self.summary["waiting"], self.on_hand(self.pads)), (7, False, -2))

    def test_ordered_quantities(self):
        """Parts invoiced by order are invoiced in full, also when some still have to come."""
        self.pads.invoice_policy = "order"
        order = self.sell((self.pads, 7))
        self.assertEqual((order.order_line.qty_delivered, order.invoice_ids.amount_untaxed), (5, 700))

    def test_tracked_part_waits(self):
        part = self._part("TR-1", "Control Unit", 10, tracking="serial")
        order = self.sell((part, 1), (self.pads, 1))
        self.assertTrue(self.summary["waiting"])
        self.assertFalse(order.invoice_ids)

    def test_discount_limit(self):
        with self.assertRaises(AccessError):
            self.sell((self.pads, 1, 11))
        self.assertEqual(self.sell((self.pads, 1, 25), user=self.boss).amount_untaxed, 75)

    def test_checks(self):
        for lines in ([], [(self.pads, 0)], [(self.pads, -1)], [(self.pads, 1, -5)], [(self.shop.core_product_id, 1)]):
            with self.assertRaises(UserError):
                self.sell(*lines)
        with self.assertRaises(UserError):
            self.sell((self.pads, 1), mode="steal")
        with self.assertRaises(UserError):
            self.sell((self.pads, 1), journal_id=self.company_data["default_journal_misc"].id)

    def test_walk_in_and_new_customer(self):
        self.assertEqual(self.sell((self.pads, 1), partner_id=False).partner_id, self.shop.walkin_partner_id)
        new = self.counter().add_customer("New One", "+91 98888 00000", self.shop.id)
        self.assertEqual(self.counter().find_customers("98888", self.shop.id)[0]["id"], new["id"])
        self.assertFalse(self.counter().find_customers("9", self.shop.id))

    def test_two_steps_warehouse(self):
        self.shop.warehouse_id.delivery_steps = "pick_ship"
        order = self.sell((self.pads, 1))
        self.assertTrue(self.summary["waiting"])
        self.assertFalse(order.invoice_ids)

    def test_shop_made_before_the_accounts(self):
        """The payment buttons come as soon as there are journals; later a manager may take them away."""
        self.shop.journal_ids = [(5,)]
        self.assertEqual(len(self.counter().get_data()["journals"]), 2)
        self.sell((self.pads, 1))
        self.shop.journal_ids = [(5,)]
        self.assertFalse(self.counter().get_data()["journals"])
