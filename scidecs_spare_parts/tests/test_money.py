# -*- coding: utf-8 -*-
from unittest.mock import patch

from odoo.exceptions import UserError
from odoo.tests import tagged

from ..models import compat
from .common import PartsCommon


@tagged("post_install", "-at_install")
class TestMoney(PartsCommon):

    def _full_accounting(self):
        """As with Odoo's full accounting: no outstanding accounts, and invoices that wait for the bank statement."""
        lines = (self.cash | self.bank).inbound_payment_method_line_ids | (self.cash | self.bank).outbound_payment_method_line_ids
        lines.payment_account_id = False
        mocked = patch.object(self.env.registry["account.move"], "_get_invoice_in_payment_state", lambda move: "in_payment")
        mocked.start()
        self.addCleanup(mocked.stop)

    def test_paid_with_full_accounting(self):
        self._full_accounting()
        order = self.sell((self.pads, 1), journal_id=self.cash.id)
        self.assertEqual((self.summary["to_pay"], order.invoice_ids.amount_residual), (0, 0))
        claim = self.claim(order, self.pads, journal_id=self.cash.id)
        claim.action_accept()
        self.env.invalidate_all()
        self.assertEqual((claim.credit_ids.amount_total, claim.credit_ids.amount_residual), (110, 0))
        paid = self.env["account.payment"].search([("partner_id", "=", self.customer.id)])
        self.assertEqual(sorted((p.payment_type, p.amount) for p in paid), [("inbound", 110), ("outbound", 110)])
        self.assertTrue(all(p.move_id for p in paid))

    def test_refund_of_invoice_paid_in_odoo(self):
        """The invoice was paid on Odoo's own screen, without a journal entry: the refund is still paid out."""
        self._full_accounting()
        order = self.sell((self.pads, 1))
        self.env["account.payment.register"].with_context(active_model="account.move", active_ids=order.invoice_ids.ids).create({
            "journal_id": self.cash.id})._create_payments()
        claim = self.claim(order, self.pads, journal_id=self.cash.id)
        claim.action_accept()
        self.env.invalidate_all()
        self.assertEqual(claim.credit_ids.amount_residual, 0)
        self.assertEqual(self.env["account.payment"].search_count([("partner_id", "=", self.customer.id), ("payment_type", "=", "outbound"), ("amount", "=", 110)]), 1)

    def test_whole_amount_with_instalments(self):
        self.customer.property_payment_term_id = self.env["account.payment.term"].create({"name": "30/70", "line_ids": [
            (0, 0, {"value": "percent", "value_amount": 30, "nb_days": 0}), (0, 0, {"value": "percent", "value_amount": 70, "nb_days": 30})]})
        order = self.sell((self.pads, 1), journal_id=self.cash.id)
        self.assertEqual((self.summary["to_pay"], order.invoice_ids.amount_residual), (0, 0))

    def test_changed_list_is_not_lost(self):
        order = self.sell((self.pads, 1), token="t-1", mode="quote")
        self.assertEqual(self.sell((self.pads, 1), token="t-1", mode="quote"), order)
        for lines, mode in ((((self.pads, 2),), "quote"), (((self.pads, 1), (self.oil, 1)), "quote"), (((self.pads, 1),), "sell")):
            with self.assertRaises(UserError):
                self.sell(*lines, token="t-1", mode=mode)

    def test_only_deposits_are_deposits(self):
        order = self.sell((self.starter, 1), (self.pads, 1), mode="quote")
        pads = order.order_line.filtered(lambda l: l.product_id == self.pads)
        starter = order.order_line.filtered(lambda l: l.product_id == self.starter)
        with self.assertRaises(UserError):
            pads.with_user(self.seller).parts_core_line_id = starter

    def test_deposit_follows_the_part(self):
        order = self.sell((self.starter, 1), mode="quote")
        part = order.order_line.filtered(lambda l: l.product_id == self.starter)
        deposit = order.order_line - part
        part.product_uom_qty = 3
        self.assertEqual(deposit.product_uom_qty, 3)
        twin = order.copy()
        self.assertFalse(twin.parts_core_missing)
        new = twin.order_line.filtered("parts_core_line_id")
        self.assertEqual((len(twin.order_line), new.parts_core_line_id.product_id, new.product_uom_qty), (2, self.starter, 3))
        part[compat.field_named(self.env, "sale.order.line", "product_uom_id", "product_uom")] = self.env.ref("uom.product_uom_dozen")
        self.assertEqual(deposit.product_uom_qty, 36)
        order.action_parts_add_cores()
        self.assertEqual(len(order.order_line), 2)

    def test_replacement_of_uncounted_part(self):
        self._stock(self.pads, 1)
        part = self.env["product.product"].create({"name": "Clip", "default_code": "CL-1", "type": "consu", "list_price": 1, "invoice_policy": "delivery"})
        order = self.sell((part, 1))
        claim = self.claim(order, part, kind="warranty", settle="replace", goods="none", note="Broken")
        claim.with_user(self.boss).action_accept()
        self.assertEqual((claim.state, len(claim.picking_ids)), ("done", 1))

    def test_supplier_in_dozens(self):
        """The list and the purchase order count in the unit of the part."""
        dozen = self.env.ref("uom.product_uom_dozen")
        supplier = self.env["res.partner"].create({"name": "Supplier"})
        field = compat.field_named(self.env, "product.supplierinfo", "uom_id", "product_uom_id", "product_uom")
        if not self.env["product.supplierinfo"]._fields[field].related:
            self.filter.seller_ids = [(0, 0, {"partner_id": supplier.id, "min_qty": 1, field: dozen.id})]
        else:
            self.filter.uom_po_id = dozen
            self.filter.seller_ids = [(0, 0, {"partner_id": supplier.id, "min_qty": 1})]
        self.env["parts.place"].create({"product_id": self.filter.id, "shop_id": self.shop.id, "min_qty": 5, "max_qty": 5})
        Reorder = self.env(user=self.boss)["parts.reorder"]
        Reorder.action_open()
        line = Reorder.search([("product_id", "=", self.filter.id)])
        self.assertEqual(line.quantity, 12)
        if "purchase.order" in self.env:
            self.boss.write({compat.OWN_GROUPS_FIELD: [(4, self.env.ref("purchase.group_purchase_user").id)]})
            order = self.env["purchase.order"].browse(line.action_order()["domain"][0][2])
            unit = compat.field_named(self.env, "purchase.order.line", "product_uom_id", "product_uom", "uom_id")
            self.assertEqual((order.order_line.product_qty, order.order_line[unit]), (12, self.filter.uom_id))
