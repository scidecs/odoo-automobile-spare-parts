# -*- coding: utf-8 -*-
import json

from odoo.addons.account.tests.common import AccountTestInvoicingCommon
from odoo.tests import new_test_user

from ..models import compat

try:
    from odoo.service.model import call_kw  # Odoo 19 and later
except ImportError:
    from odoo.api import call_kw


class PartsCommon(AccountTestInvoicingCommon):
    """Invented parts and vehicles only."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.company_data["company"]
        cls.env = cls.env(context=dict(cls.env.context, tracking_disable=True))
        cls.env.user.write({"company_ids": [(4, cls.company.id)], "company_id": cls.company.id,
                            compat.OWN_GROUPS_FIELD: [(4, cls.env.ref("scidecs_spare_parts.group_parts_manager").id)]})
        env = cls.env
        cls.shop = env["parts.shop"]._get(cls.company)
        cls.tax = env["account.tax"].create({"name": "T10", "amount": 10, "type_tax_use": "sale", "company_id": cls.company.id})
        cls.shop.sudo().core_product_id.taxes_id = [(6, 0, cls.tax.ids)]
        cls.cash, cls.bank = cls.company_data["default_journal_cash"], cls.company_data["default_journal_bank"]
        cls.shop.journal_ids = [(6, 0, (cls.cash | cls.bank).ids)]
        cls.nova = env["parts.make"].create({"name": "Nova"})
        cls.orbit = env["parts.make"].create({"name": "Orbit"})
        cls.comet = env["parts.model"].create({"name": "Comet", "make_id": cls.nova.id, "year_from": 2010, "year_to": 2020,
                                               "engine_ids": [(0, 0, {"name": "1.4 petrol"}), (0, 0, {"name": "2.0 diesel"})]})
        cls.star = env["parts.model"].create({"name": "Star", "make_id": cls.nova.id})
        cls.moon = env["parts.model"].create({"name": "Moon", "make_id": cls.orbit.id})
        cls.petrol, cls.diesel = cls.comet.engine_ids.sorted("name")
        cls.pads = cls._part("BP-1001", "Brake Pads", 100, 5, shelf="B-04",
                             numbers=[("04465-0K240", "original"), ("XB 220", "alternative"), ("BP-0900", "replaced")],
                             fits=[(cls.comet, cls.petrol, 2015, 2019)])
        cls.cheap = cls._part("CH-77", "Brake Pads Budget", 60, 3, numbers=[("044650K240", "original")], fits=[(cls.comet, None, 0, 0)])
        cls.filter = cls._part("OF-5", "Oil Filter", 20, 0, fits=[(cls.star, None, 2012, 0)])
        cls.oil = cls._part("OIL-5W30", "Engine Oil 5W30", 40, 10, parts_universal=True)
        cls.starter = cls._part("ST-300", "Starter Motor", 200, 4, parts_core_amount=50, parts_warranty_months=12)
        cls.customer = env["res.partner"].create({"name": "Customer One", "phone": "+91 90000 12345"})
        cls.seller = cls._user("parts_seller", "scidecs_spare_parts.group_parts_seller")
        cls.boss = cls._user("parts_boss", "scidecs_spare_parts.group_parts_manager")
        cls.plain = cls._user("parts_plain", "base.group_user")

    @classmethod
    def _user(cls, login, groups):
        return new_test_user(cls.env, login=login, groups=groups, company_id=cls.company.id, company_ids=[(6, 0, cls.company.ids)])

    @classmethod
    def _part(cls, code, name, price, stock=0, numbers=(), fits=(), shelf=None, **vals):
        part = cls.env["product.product"].create(dict(
            compat.storable_values(cls.env), name=name, default_code=code, list_price=price, standard_price=price / 2, taxes_id=[(6, 0, cls.tax.ids)], invoice_policy="delivery",
            parts_number_ids=[(0, 0, {"name": n, "kind": k}) for n, k in numbers],
            parts_fitment_ids=[(0, 0, {"make_id": m.make_id.id, "model_id": m.id, "engine_id": e.id if e else False, "year_from": a, "year_to": b}) for m, e, a, b in fits], **vals))
        if stock:
            cls._stock(part, stock)
        if shelf:
            cls.env["parts.place"].create({"product_id": part.id, "shop_id": cls.shop.id, "shelf": shelf})
        return part

    @classmethod
    def _stock(cls, part, quantity, shop=None):
        cls.env["stock.quant"]._update_available_quantity(part, (shop or cls.shop).warehouse_id.lot_stock_id, quantity)

    def counter(self, user=None):
        self.env.flush_all()
        self.env.invalidate_all()
        return self.env(user=user or self.seller)["parts.counter"]

    def rpc(self, method, *args, user=None):
        """Call the counter the way the browser does: some method names mean something special to Odoo there."""
        return json.loads(json.dumps(call_kw(self.counter(user), method, list(args), {})))

    def find(self, text="", user=None, **vehicle):
        out = self.rpc("find_parts", text, {key: getattr(value, "id", value) for key, value in vehicle.items()}, False, False, self.shop.id, user=user)
        self.codes = [item["code"] for item in out["items"]]
        return out

    def cart(self, *lines, **vals):
        return dict({"partner_id": self.customer.id, "lines": [{"product_id": l[0].id, "quantity": l[1], "discount": l[2] if len(l) > 2 else 0} for l in lines]}, **vals)

    def sell(self, *lines, user=None, mode="sell", **vals):
        self.summary = self.rpc("save", self.cart(*lines, **vals), mode, self.shop.id, user=user)
        self.env.invalidate_all()
        return self.env["sale.order"].browse(self.summary["id"])

    def on_hand(self, part, location=None):
        part.invalidate_recordset()
        return sum(self.env["stock.quant"].search([("product_id", "=", part.id), ("location_id", "=", (location or self.shop.warehouse_id.lot_stock_id).id)]).mapped("quantity"))

    def sold_days_ago(self, order, days):
        """As if the invoice had been posted some days ago."""
        invoice = order.invoice_ids.filtered(lambda m: m.move_type == "out_invoice")
        self.env.flush_all()
        self.env.cr.execute("UPDATE account_move SET invoice_date = invoice_date - %s WHERE id = ANY(%s)", [days, invoice.ids])
        invoice.invalidate_recordset(["invoice_date"])
        invoice.modified(["invoice_date"])
        self.env.flush_all()

    def claim(self, order, part, user=None, **vals):
        line = order.order_line.filtered(lambda l: l.product_id == part)
        claim = self.env(user=user or self.seller)["parts.return"].create(dict({"order_id": order.id, "sale_line_id": line.id, "shop_id": self.shop.id, "quantity": 1}, **vals))
        self.env.flush_all()
        return claim
