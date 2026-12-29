# -*- coding: utf-8 -*-
from datetime import timedelta

from odoo import fields
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import tagged

from .common import PartsCommon


@tagged("post_install", "-at_install")
class TestReturn(PartsCommon):

    def test_return_with_money_back(self):
        order = self.sell((self.pads, 3, 10), journal_id=self.cash.id)
        claim = self.claim(order, self.pads, quantity=2, journal_id=self.cash.id)
        self.assertEqual(claim.possible_qty, 3)
        claim.action_accept()
        self.env.invalidate_all()
        # The credit note keeps the discount and the tax of the invoice.
        self.assertEqual((claim.state, claim.credit_ids.amount_untaxed, claim.credit_ids.amount_total, claim.credit_ids.amount_residual), ("done", 180, 198, 0))
        self.assertEqual((self.on_hand(self.pads), order.order_line.qty_delivered, order.order_line.qty_to_invoice), (4, 1, 0))
        with self.assertRaises(UserError):
            self.claim(order, self.pads, quantity=2).action_accept()
        with self.assertRaises(UserError):
            claim.action_accept()

    def test_damaged_part_is_not_for_sale(self):
        order = self.sell((self.pads, 1))
        claim = self.claim(order, self.pads, goods="damaged", reason="damaged")
        claim.action_accept()
        self.assertEqual((self.on_hand(self.pads), self.on_hand(self.pads, self.shop.damaged_location_id)), (4, 1))
        self.assertEqual(self.find("bp1001")["items"][0]["free"], 4)
        self.assertEqual(order.invoice_ids.filtered(lambda m: m.move_type == "out_invoice").amount_residual, 0)

    def test_deposit_goes_back_too(self):
        order = self.sell((self.starter, 2))
        claim = self.claim(order, self.starter)
        self.assertTrue(claim.has_core)
        claim.action_accept()
        self.env.invalidate_all()
        self.assertEqual((claim.credit_ids.amount_untaxed, order.parts_core_ids.open_qty), (250, 1))
        self.assertFalse(any(line.qty_to_invoice for line in order.order_line))

    def test_seller_limits(self):
        order = self.sell((self.starter, 2))
        with self.assertRaises(AccessError):
            self.claim(order, self.starter, kind="warranty", goods="damaged", reason="faulty").action_accept()
        with self.assertRaises(AccessError):
            self.claim(order, self.starter, goods="none").action_accept()
        self.sold_days_ago(order, 15)
        order.with_user(self.seller).write({"date_order": fields.Datetime.now()})
        late = self.claim(order, self.starter)
        with self.assertRaises(AccessError):
            late.action_accept()
        # A date typed into the past does not help.
        late.date = fields.Date.today() - timedelta(days=10)
        with self.assertRaises(AccessError):
            late.action_accept()
        late.with_user(self.boss).action_accept()
        self.assertEqual((late.state, late.decided_by_id), ("done", self.boss))

    def test_warranty_replacement(self):
        order = self.sell((self.starter, 1))
        claim = self.claim(order, self.starter, kind="warranty", goods="damaged", settle="replace", reason="faulty", note="Clicks, does not turn")
        self.assertFalse(claim.late)
        claim.with_user(self.boss).action_accept()
        self.env.invalidate_all()
        self.assertEqual((len(claim.picking_ids), self.on_hand(self.starter), self.on_hand(self.starter, self.shop.damaged_location_id)), (2, 2, 1))
        self.assertFalse(claim.credit_ids)
        line = order.order_line.filtered(lambda l: l.product_id == self.starter)
        self.assertEqual((line.qty_delivered, line.qty_to_invoice), (1, 0))
        claim.write({"supplier_id": self.customer.id, "supplier_state": "sent"})

    def test_replacement_needs_stock(self):
        order = self.sell((self.starter, 4))
        claim = self.claim(order, self.starter, kind="warranty", goods="damaged", settle="replace", reason="faulty")
        with self.assertRaises(UserError):
            claim.with_user(self.boss).action_accept()

    def test_credit_without_the_part(self):
        order = self.sell((self.pads, 2))
        claim = self.claim(order, self.pads, goods="none")
        claim.with_user(self.boss).action_accept()
        self.env.invalidate_all()
        self.assertEqual((claim.credit_ids.amount_untaxed, order.order_line.qty_to_invoice, order.order_line.qty_delivered), (100, 0, 2))
        # It counts as taken back: only one more can be credited.
        self.assertEqual(self.claim(order, self.pads).possible_qty, 1)

    def test_refuse_needs_a_reason(self):
        claim = self.claim(self.sell((self.pads, 1)), self.pads)
        with self.assertRaises(UserError):
            claim.action_refuse()
        claim.note = "Used"
        claim.action_refuse()
        self.assertEqual(claim.state, "refused")
        with self.assertRaises(UserError):
            claim.quantity = 5

    def test_part_of_another_sale(self):
        first, second = self.sell((self.pads, 1)), self.sell((self.pads, 1))
        with self.assertRaises(ValidationError):
            self.env["parts.return"].create({"order_id": first.id, "sale_line_id": second.order_line.id, "shop_id": self.shop.id})

    def test_credit_note_made_in_odoo_counts(self):
        order = self.sell((self.pads, 2))
        invoice = order.invoice_ids
        credit = invoice._reverse_moves([{"invoice_date": invoice.invoice_date}])
        credit.invoice_line_ids.quantity = 1
        credit.action_post()
        self.assertEqual(self.claim(order, self.pads).possible_qty, 1)

    def test_several_lines_on_the_invoice(self):
        order = self.sell((self.pads, 2), (self.oil, 3), (self.cheap, 1))
        claim = self.claim(order, self.oil, quantity=2)
        claim.action_accept()
        self.assertEqual((claim.credit_ids.invoice_line_ids.product_id, claim.credit_ids.amount_untaxed), (self.oil, 80))

    def test_fields_the_app_sets(self):
        order = self.sell((self.pads, 1))
        claim = self.claim(order, self.pads)
        for vals in ({"state": "done"}, {"decided_by_id": self.boss.id}, {"name": "X"}):
            with self.assertRaises(AccessError):
                claim.with_user(self.seller).write(vals)
        claim = self.env(user=self.seller)["parts.return"].with_context(default_state="done").create({"order_id": order.id, "sale_line_id": order.order_line.id, "shop_id": self.shop.id})
        self.assertEqual(claim.state, "draft")
