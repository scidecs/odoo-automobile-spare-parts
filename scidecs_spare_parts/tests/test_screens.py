# -*- coding: utf-8 -*-
import re

from odoo import models
from odoo.tests import Form, tagged
from odoo.tools import file_open

from .common import PartsCommon


@tagged("post_install", "-at_install")
class TestScreens(PartsCommon):

    def test_all_views_load(self):
        """Every action in the app menu opens for the people who see it."""
        root, seen = self.env.ref("scidecs_spare_parts.menu_scidecs_spare_parts_root"), 0
        for user in (self.seller, self.boss):
            env = self.env(user=user)
            for menu in env["ir.ui.menu"].search([("id", "child_of", root.id), ("id", "in", list(env["ir.ui.menu"]._visible_menu_ids()))]):
                action = menu.sudo().action
                if not action or action._name != "ir.actions.act_window":
                    continue
                seen += 1
                with self.subTest(user=user.login, menu=menu.name):
                    env[action.res_model].get_views([(False, mode) for mode in action.view_mode.split(",")] + [(False, "search")])
                    if action.target != "new":
                        records = env[action.res_model].search([], limit=5)
                        # Fields other apps add to Odoo's own models may need rights of their own.
                        records.read(None if action.res_model.startswith("parts.") else ["display_name"])
        self.assertGreater(seen, 8)

    def test_part_form(self):
        with Form(self.env(user=self.boss)["product.template"]) as form:
            form.name = "Water Pump"
            form.parts_core_amount = 5
            with form.parts_number_ids.new() as number:
                number.name = "WP 1"
            with form.parts_fitment_ids.new() as fit:
                fit.make_id = self.nova
                fit.model_id = self.comet
                fit.engine_id = self.petrol
                fit.make_id = self.orbit
                self.assertFalse(fit.model_id or fit.engine_id)
        self.assertEqual(form.record.parts_number_ids.key, "WP1")

    def test_return_form(self):
        order = self.sell((self.starter, 1), journal_id=self.cash.id)
        with Form(self.env(user=self.seller)["parts.return"].with_context(default_order_id=order.id)) as form:
            self.assertEqual(form.sale_line_id.product_id, self.starter)
            form.kind = "warranty"
            self.assertEqual((form.goods, form.settle, form.reason), ("damaged", "replace", "faulty"))
        with Form(self.env(user=self.seller)["parts.core.back"].with_context(default_core_id=order.parts_core_ids.id)) as form:
            self.assertEqual((form.quantity, form.amount), (1, 50))
        form.save().action_confirm()

    def test_buttons_open(self):
        order = self.sell((self.starter, 1))
        for name in ("action_parts_cores", "action_parts_returns", "action_parts_new_return"):
            self.assertTrue(getattr(order.with_user(self.seller), name)()["res_model"])
        Form(order.with_user(self.seller))

    def test_reports_render(self):
        order = self.sell((self.pads, 1))
        claim = self.claim(order, self.pads)
        self.pads.parts_place_ids.write({"min_qty": 9})
        self.env.flush_all()
        self.env["parts.reorder"].action_open()
        lines = self.env["parts.reorder"].search([("shop_id", "=", self.shop.id)])
        for name, records, text in (("return", claim, claim.name), ("reorder", lines, "BP-1001")):
            with self.subTest(report=name):
                self.assertIn(text, self.env["ir.actions.report"]._render_qweb_html("scidecs_spare_parts.report_parts_" + name, records.ids)[0].decode())

    def test_styles_compile(self):
        """One mistake in a style sheet takes the colours of the whole database away."""
        bundle = self.env["ir.qweb"]._get_asset_bundle("web.assets_backend", css=True, js=False)
        bundle.preprocess_css()
        self.assertFalse(bundle.css_errors)

    def test_own_names_only(self):
        """Every field we add to a model of Odoo starts with parts_, so other apps such as our garage app can't clash with it."""
        fields = self.env["ir.model.data"].search([("module", "=", "scidecs_spare_parts"), ("model", "=", "ir.model.fields")]).mapped("res_id")
        for field in self.env["ir.model.fields"].browse(fields).exists():
            if not field.model.startswith("parts.") and field.name not in self.env["base"]._fields:
                self.assertTrue(field.name.startswith("parts_"), "%s.%s" % (field.model, field.name))

    def test_counter_as_the_browser_calls_it(self):
        """A method named like one of Odoo's own, such as search, breaks on Odoo 17 and 18 when the browser calls it."""
        shop = self.shop.id
        source = file_open("scidecs_spare_parts/static/src/counter/counter.js").read()
        methods = set(re.findall(r'this\.call\("(\w+)"', source))
        self.assertGreater(len(methods), 7)
        for name in methods:
            self.assertTrue(hasattr(type(self.env["parts.counter"]), name), name)
            self.assertFalse(hasattr(models.BaseModel, name), name)
        self.assertEqual(self.rpc("get_data", shop)["shop_id"], shop)
        self.assertTrue(self.rpc("get_models", self.nova.id))
        self.assertTrue(self.rpc("find_customers", "Customer One", shop))
        self.assertTrue(self.rpc("add_customer", "Customer Two", "+1 555 0101", shop)["id"])
        self.assertEqual(self.rpc("quote", self.cart((self.pads, 1)), shop)["total"], 110)
        self.assertTrue(self.rpc("log_lost", {"asked": "XY-1", "reason_id": self.env["parts.lost.reason"].search([], limit=1).id}, shop))
        self.sell((self.pads, 1))
        self.assertEqual(self.rpc("print_invoice", self.summary["id"])["type"], "ir.actions.report")
