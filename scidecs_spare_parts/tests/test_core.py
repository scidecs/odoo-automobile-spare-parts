# -*- coding: utf-8 -*-
from datetime import timedelta

from odoo import fields
from odoo.exceptions import AccessError, UserError
from odoo.tests import tagged

from .common import PartsCommon


@tagged("post_install", "-at_install")
class TestCore(PartsCommon):

    def back(self, core, quantity, user=None, journal=None):
        wizard = self.env(user=user or self.seller)["parts.core.back"].with_context(default_core_id=core.id).create({"quantity": quantity, "journal_id": journal.id if journal else False})
        wizard.action_confirm()
        self.env.invalidate_all()

    def test_deposit_is_charged_and_paid_back(self):
        order = self.sell((self.starter, 2), journal_id=self.cash.id)
        core = order.parts_core_ids
        self.assertEqual((order.amount_untaxed, order.invoice_ids.amount_untaxed), (500, 500))
        self.assertEqual((core.state, core.open_qty, core.open_amount, core.product_id), ("open", 2, 100, self.starter))
        self.back(core, 1, journal=self.cash)
        self.assertEqual((core.open_qty, core.credit_ids.amount_untaxed, core.credit_ids.amount_residual, core.credit_ids.state), (1, 50, 0, "posted"))
        self.back(core, 1)
        self.assertEqual((core.state, core.open_amount), ("done", 0))
        # The customer keeps the credit; Odoo asks for no new invoice.
        self.assertEqual(sum(core.credit_ids.mapped("amount_residual")), 55)
        self.assertFalse(any(line.qty_to_invoice for line in order.order_line))
        with self.assertRaises(UserError):
            self.back(core, 1)

    def test_unpaid_invoice_gets_lower(self):
        order = self.sell((self.starter, 1))
        self.back(order.parts_core_ids, 1)
        self.assertEqual(order.invoice_ids.filtered(lambda m: m.move_type == "out_invoice").amount_residual, 220)

    def test_too_many_or_too_late(self):
        core = self.sell((self.starter, 1)).parts_core_ids
        for quantity in (0, -1, 2):
            with self.assertRaises(UserError):
                self.back(core, quantity)
        self.sold_days_ago(core.order_id, 31)
        # The seller may change the order, but that does not move the last day.
        core.order_id.with_user(self.seller).write({"date_order": fields.Datetime.now()})
        with self.assertRaises(AccessError):
            self.back(core, 1)
        self.back(core, 1, user=self.boss)
        self.assertEqual(core.state, "done")

    def test_only_delivered_parts(self):
        """No deposit is invoiced for a part that is still to come."""
        order = self.sell((self.starter, 6))
        core = order.parts_core_ids
        self.assertEqual((core.quantity, order.invoice_ids.amount_untaxed), (4, 4 * 250))
        self._stock(self.starter, 5)
        picking = order.picking_ids.filtered(lambda p: p.state not in ("done", "cancel"))
        picking.action_assign()
        picking.move_ids.quantity, picking.move_ids.picked = 2, True
        picking.button_validate()
        self.env.invalidate_all()
        self.assertEqual((core.quantity, sum(order.order_line.mapped("qty_to_invoice"))), (6, 4))

    def test_order_made_in_sales(self):
        order = self.env["sale.order"].create({"partner_id": self.customer.id, "order_line": [(0, 0, {"product_id": self.starter.id, "product_uom_qty": 2})]})
        self.assertTrue(order.parts_core_missing)
        order.action_parts_add_cores()
        self.assertFalse(order.parts_core_missing)
        self.assertEqual(order.amount_untaxed, 500)
        order.action_confirm()
        self.assertEqual((order.parts_core_ids.state, order.parts_core_count), ("waiting", 1))
        order.with_context(disable_cancel_warning=True).action_cancel()
        self.assertEqual(order.parts_core_ids.state, "cancel")
        copy = order.copy()
        self.assertFalse(copy.parts_core_ids or copy.parts_core_missing)
        self.assertEqual(copy.order_line.parts_core_line_id.product_id, self.starter)

    def test_seller_cannot_change_the_book(self):
        core = self.sell((self.starter, 1)).parts_core_ids
        with self.assertRaises(AccessError):
            core.with_user(self.seller).write({"returned_qty": 0, "cancelled": True})
