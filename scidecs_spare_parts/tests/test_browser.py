# -*- coding: utf-8 -*-
from odoo.tests import HttpCase, tagged

from ..models import compat
from .common import PartsCommon

# Waits for a text or an element, then goes on. Any error on the page fails the test by itself.
STEPS = """
(async () => {
    const until = async (what, test) => {
        for (let i = 0; i < 150; i++) {
            const found = test();
            if (found) {
                return found;
            }
            await new Promise((resolve) => setTimeout(resolve, 100));
        }
        throw new Error("not found: " + what + " | " + document.body.innerText.slice(0, 600));
    };
    const button = (text) => [...document.querySelectorAll("button")].find((b) => b.innerText.trim().startsWith(text) && !b.disabled);
    const text = (words) => until(words, () => document.body.innerText.includes(words));
    %s
    console.log("test successful");
})().catch((error) => console.error(error.message));
"""


@tagged("post_install", "-at_install")
class TestBrowser(PartsCommon, HttpCase):

    def _open(self, action, steps, login):
        action = self.env.ref("scidecs_spare_parts." + action)
        url = "/odoo/action-%s" % action.id if compat.ODOO_MAJOR >= 18 else "/web#action=%s" % action.id
        self.env.flush_all()
        self.browser_js(url, STEPS % steps, login=login, timeout=90)
        self.env.invalidate_all()

    def test_sell_at_the_counter(self):
        """Type an old number, put the part on the list, sell it."""
        before = self.on_hand(self.pads)
        self._open("action_parts_counter", """
            const box = await until("search box", () => document.querySelector(".o_parts_search"));
            box.value = "xb220";
            box.dispatchEvent(new Event("input", { bubbles: true }));
            await text("BP-1001");
            (await until("Add", () => button("Add"))).click();
            await text("110.00");
            (await until("Sell", () => button("Sell"))).click();
            await text("Next Customer");
        """, "parts_seller")
        order = self.env["sale.order"].search([("parts_shop_id", "=", self.shop.id)], order="id desc", limit=1)
        self.assertEqual((order.order_line.product_id, order.amount_total, order.invoice_ids.state), (self.pads, 110, "posted"))
        self.assertEqual(self.on_hand(self.pads), before - 1)

    def test_years_without_a_comma(self):
        self._open("action_parts_model", """
            await text("Comet");
            await text("2010");
            if (document.body.innerText.includes("2,010")) {
                throw new Error("a year is shown like an amount");
            }
        """, "parts_boss")
