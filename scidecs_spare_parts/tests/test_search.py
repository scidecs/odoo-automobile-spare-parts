# -*- coding: utf-8 -*-
from odoo.exceptions import ValidationError
from odoo.tests import tagged

from ..models.parts_number import number_key
from .common import PartsCommon


@tagged("post_install", "-at_install")
class TestSearch(PartsCommon):

    def test_number_key(self):
        self.assertEqual(number_key("04465-0k 240."), "044650K240")
        self.assertEqual(number_key(None), "")

    def test_by_any_number(self):
        """The own number, an original one, one of another brand and an old one lead to the part, however they are typed."""
        for text in ("bp1001", "BP-1001", " bp 1001 "):
            self.find(text)
            self.assertEqual(self.codes[0], "BP-1001", text)
        found = self.find("xb220")
        self.assertEqual(self.codes, ["BP-1001"])
        self.assertEqual((found["items"][0]["matched"]["name"], found["items"][0]["matched"]["kind"], found["items"][0]["matched"]["exact"]), ("XB 220", "alternative", True))
        self.assertEqual(self.find("BP0900")["items"][0]["matched"]["kind"], "replaced")
        self.find("0k240")
        self.assertEqual(sorted(self.codes), ["BP-1001", "CH-77"])

    def test_by_name_and_barcode(self):
        self.filter.barcode = "4006381333931"
        self.find("4006381333931")
        self.assertEqual(self.codes, ["OF-5"])
        self.find("pads brake")
        self.assertEqual(sorted(self.codes), ["BP-1001", "CH-77"])
        self.pads.name = "Frein à Disque"
        self.find("frein a disque")
        self.assertEqual(self.codes, ["BP-1001"])
        self.assertFalse(self.find("%%")["items"])
        self.assertFalse(self.find("b")["items"])

    def test_card(self):
        item = self.find("bp1001")["items"][0]
        self.assertEqual((item["free"], item["shelf"], item["price"], item["stocked"]), (5, "B-04", 100, True))
        self.assertFalse(item["matched"])
        # The part with the same original number is offered with its own price.
        self.assertEqual([(o["code"], o["price"], o["free"]) for o in item["instead"]], [("CH-77", 60, 3)])

    def test_by_vehicle(self):
        self.find(make_id=self.nova, model_id=self.comet)
        self.assertEqual(self.codes, ["BP-1001", "CH-77", "OIL-5W30"])
        self.find(make_id=self.nova, model_id=self.comet, year=2014)
        self.assertEqual(self.codes, ["CH-77", "OIL-5W30"])
        self.find(make_id=self.nova, model_id=self.comet, year=2015, engine_id=self.petrol)
        self.assertEqual(self.codes, ["BP-1001", "CH-77", "OIL-5W30"])
        self.find(make_id=self.nova, model_id=self.comet, engine_id=self.diesel)
        self.assertEqual(self.codes, ["CH-77", "OIL-5W30"])
        self.find(make_id=self.nova, model_id=self.star, year=2024)
        self.assertEqual(self.codes, ["OF-5", "OIL-5W30"])
        # A make alone is no answer yet, a make-wide fitment is one for each of its models.
        self.assertFalse(self.find(make_id=self.nova)["items"])
        self.env["parts.fitment"].create({"product_tmpl_id": self.filter.product_tmpl_id.id, "make_id": self.orbit.id})
        self.find(make_id=self.orbit, model_id=self.moon)
        self.assertEqual(self.codes, ["OF-5", "OIL-5W30"])

    def test_text_and_vehicle(self):
        found = self.find("brake", make_id=self.nova, model_id=self.comet, year=2014)
        self.assertEqual((self.codes, found["beyond"], found["items"][0]["fit"]), (["CH-77"], False, "yes"))
        # The alternative says that it is not listed for this vehicle.
        self.assertEqual([(o["code"], o["fit"]) for o in found["items"][0]["instead"]], [("BP-1001", "no")])
        found = self.find("oil filter", make_id=self.orbit, model_id=self.moon)
        self.assertEqual((self.codes, found["beyond"], found["items"][0]["fit"]), (["OF-5"], True, "no"))
        self.assertEqual(self.find("oil", make_id=self.orbit, model_id=self.moon)["items"][0]["fit"], "universal")

    def test_replaced_part(self):
        """An old part points at the one sold today, also over two steps."""
        old = self._part("BP-0800", "Brake Pads Old", 90)
        older = self._part("BP-0700", "Brake Pads Older", 80)
        older.product_tmpl_id.parts_replaced_by_id = old.product_tmpl_id
        old.product_tmpl_id.parts_replaced_by_id = self.pads.product_tmpl_id
        item = self.find("bp0700")["items"][0]
        self.assertIn("BP-1001", item["replaced_by"])
        self.assertEqual(item["instead"][0]["code"], "BP-1001")
        with self.assertRaises(ValidationError):
            self.pads.product_tmpl_id.parts_replaced_by_id = older.product_tmpl_id

    def test_exact_first_then_stock(self):
        self._part("AB12", "Clip", 1)
        self._part("AB123", "Clip Long", 1, 5)
        self._part("AB124", "Clip Wide", 1)
        self.find("ab12")
        self.assertEqual(self.codes, ["AB12", "AB123", "AB124"])

    def test_categories(self):
        brakes = self.env["product.category"].create({"name": "Brakes"})
        self.pads.categ_id = brakes
        found = self.find(make_id=self.nova, model_id=self.comet)
        self.assertIn(("Brakes", 1), [(c["name"], c["count"]) for c in found["categories"]])
        only = self.counter().find_parts("", {"make_id": self.nova.id, "model_id": self.comet.id}, brakes.id, False, self.shop.id)
        self.assertEqual([i["code"] for i in only["items"]], ["BP-1001"])

    def test_not_for_sale(self):
        self.pads.sale_ok = False
        self.cheap.active = False
        self.assertFalse(self.find("0k240")["items"])

    def test_customer_price(self):
        """Customer price levels are Odoo price lists."""
        # Odoo 17 switches price lists on together with a second currency, which Odoo's own test company has.
        self.env["res.config.settings"].create({"group_product_pricelist": False}).execute()
        self.env.invalidate_all()
        self.assertFalse(self.shop.pricelists_on)
        self.shop.action_pricelists_on()
        self.env.invalidate_all()
        self.assertTrue(self.shop.pricelists_on)
        fields = self.env["product.pricelist.item"]._fields
        discount = {"compute_price": "percentage", "percent_price": 20} if "percent_price" in fields else {"compute_price": "discount", "price_discount": 20}
        level = self.env["product.pricelist"].create({"name": "Workshops", "company_id": self.company.id, "item_ids": [
            (0, 0, dict({"applied_on": "3_global"}, **discount))]})
        self.customer.with_company(self.company).property_product_pricelist = level
        found = self.counter().find_parts("bp1001", {}, False, self.customer.id, self.shop.id)
        self.assertEqual(found["items"][0]["price"], 80)
        self.assertEqual(self.find("bp1001")["items"][0]["price"], 100)
        self.assertEqual(self.counter().quote(self.cart((self.pads, 2)), self.shop.id)["untaxed"], 160)

    def test_other_shop(self):
        warehouse = self.env["stock.warehouse"].create({"name": "North", "code": "NOR", "company_id": self.company.id})
        north = self.env["parts.shop"].create({"name": "North", "warehouse_id": warehouse.id, "company_id": self.company.id})
        self.assertEqual(north.core_product_id, self.shop.core_product_id)
        self._stock(self.filter, 7, north)
        item = self.find("of5")["items"][0]
        self.assertEqual((item["free"], item["away"]), (0, 7))

    def test_years(self):
        for first, last in ((2019, 2015), (15, 0)):
            with self.assertRaises(ValidationError):
                self.env["parts.fitment"].create({"product_tmpl_id": self.oil.product_tmpl_id.id, "make_id": self.nova.id, "year_from": first, "year_to": last})
        with self.assertRaises(ValidationError):
            self.env["parts.fitment"].create({"product_tmpl_id": self.oil.product_tmpl_id.id, "make_id": self.nova.id, "model_id": self.moon.id})
