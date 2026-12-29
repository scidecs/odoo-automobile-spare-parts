# -*- coding: utf-8 -*-
import base64
import csv
import datetime
import io
import sys
from unittest.mock import patch

import xlsxwriter

from odoo.exceptions import AccessError, UserError
from odoo.tests import tagged

from ..controllers.template import template_file
from ..models import compat
from ..wizard import excel
from ..wizard.parts_import import COLUMNS, BadCell, amount, cell_text
from .common import PartsCommon

HEAD = ["Part Number", "Name", "Brand", "Category", "Price", "Cost", "In Stock", "Shelf", "Minimum", "Original Numbers", "Replaced By", "Make", "Model", "Engine", "From Year", "To Year"]


@tagged("post_install", "-at_install")
class TestImport(PartsCommon):

    def excel_file(self, rows):
        out = io.BytesIO()
        book = xlsxwriter.Workbook(out, {"in_memory": True})
        sheet, day = book.add_worksheet(), book.add_format({"num_format": "yyyy-mm-dd"})
        for line, row in enumerate(rows):
            for column, value in enumerate(row):
                if isinstance(value, datetime.date):
                    sheet.write_datetime(line, column, value, day)
                elif value != "":
                    sheet.write(line, column, value)
        book.close()
        return out.getvalue()

    def load(self, rows, head=HEAD, kind=None, user=None):
        """The same rows as Excel or CSV. A plain Odoo 17 on Python 3.12 can't read Excel files, so there it is CSV."""
        kind = kind or ("xlsx" if excel.can_read() else "csv")
        if kind == "csv":
            out = io.StringIO()
            csv.writer(out, delimiter=";").writerows([head] + rows)
            data = out.getvalue().encode("utf-8-sig")
        else:
            data = self.excel_file([head] + rows)
        wizard = self.env(user=user or self.boss)["parts.import"].create({"file": base64.b64encode(data).decode(), "filename": "x." + kind, "shop_id": self.shop.id})
        wizard.action_check()
        return wizard

    def part(self, code):
        return self.env["product.product"].search([("default_code", "=", code)])

    def test_new_parts(self):
        wizard = self.load([
            ["N-1", "Clutch Kit", "Zeta", "Drive / Clutch", 250.5, 100, 4, "C-01", 2, "11-22-33; 44 55 66", "N-2", "Vega", "Mira", "1.0", 2011, 2014],
            ["N-1", "", "", "", "", "", "", "", "", "", "", "Vega", "Luna", "", "", ""],
            ["N-2", "Clutch Kit New", "zeta", "Drive / Clutch", 300, 120, "", "", "", "", "", "", "", "", "", ""],
        ])
        self.assertEqual((wizard.row_count, wizard.new_count, wizard.update_count, wizard.fitment_count, wizard.number_count, wizard.vehicle_count, wizard.problem_count), (3, 2, 0, 2, 2, 4, 0))
        self.assertFalse(self.part("N-1"), "the check saves nothing")
        wizard.action_import()
        self.env.invalidate_all()
        one, two = self.part("N-1"), self.part("N-2")
        self.assertEqual((one.list_price, one.standard_price, one.parts_brand_id.name, one.categ_id.complete_name), (250.5, 100, "Zeta", "Drive / Clutch"))
        self.assertEqual((two.parts_brand_id, one.product_tmpl_id.parts_replaced_by_id), (one.parts_brand_id, two.product_tmpl_id))
        self.assertEqual((one.parts_place_ids.shelf, one.parts_place_ids.min_qty, self.on_hand(one)), ("C-01", 2, 4))
        self.assertEqual(len(one.parts_fitment_ids), 2)
        self.find("445566")
        self.assertEqual(self.codes, ["N-1"])
        # The same file again changes nothing: no second stock, numbers or vehicles.
        again = self.load([["N-1", "Clutch Kit", "Zeta", "", 260, "", 9, "", "", "112233", "", "vega", "mira", "1.0", 2011, 2014]])
        self.assertEqual((again.new_count, again.update_count, again.number_count, again.fitment_count, again.vehicle_count), (0, 1, 0, 0, 0))
        again.action_import()
        self.env.invalidate_all()
        self.assertEqual((one.list_price, self.on_hand(one), len(one.parts_fitment_ids), len(one.parts_number_ids)), (260, 4, 2, 2))

    def test_problems_are_shown_and_left_out(self):
        rows = [
            ["G-1", "Good", "", "", 10] + [""] * 11,
            ["B-1", "Bad price", "", "", "1,234"] + [""] * 11,
            ["B-2", ""] + [""] * 14,
            ["", "No number"] + [""] * 14,
            ["B-3", "Bad year"] + [""] * 9 + ["Vega", "Mira", "", 2015, 2011],
            ["B-4", "Bad link"] + [""] * 8 + ["NOPE", "", "", "", "", ""],
            ["B-5", "First"] + [""] * 14,
            ["B-5", "Second"] + [""] * 14,
            ["B-6", "No make"] + [""] * 10 + ["Mira", "", "", ""],
        ]
        wizard = self.load(rows)
        self.assertEqual(sorted(wizard.problem_ids.mapped("row")), [3, 4, 5, 6, 7, 9, 10])
        self.assertEqual((wizard.new_count, wizard.problem_count), (1, 7))
        wizard.action_import()
        self.assertTrue(self.part("G-1"))
        self.assertFalse(self.env["product.product"].search([("default_code", "like", "B-_")]).filtered(lambda p: p.default_code[:2] == "B-"))

    def _excel_and_csv_agree(self):
        rows = [["00-7", "Clutch Kit", "Zeta", "", 250.5, 100, 4], [90915, "Pump", "", "", 12, "", True], [datetime.date(2026, 5, 3), "Date", "", "", 1]]
        found = [self.env["parts.import"].create({"file": base64.b64encode(data).decode(), "shop_id": self.shop.id})._read()
                 for data in (self.excel_file([HEAD] + rows), "\n".join([";".join(HEAD), "00-7;Clutch Kit;Zeta;;250.5;100;4", "90915;Pump;;;12;;yes"]).encode())]
        self.assertEqual([line for line, _text in found[0][2]], [4], "the cell that Excel turned into a date")
        self.assertEqual([{k: v for k, v in values.items() if v} for _line, values in found[0][0]][:2], [{k: v for k, v in values.items() if v} for _line, values in found[1][0]])

    def test_excel_readers(self):
        """Every way to read Excel files that this Odoo brings gives the same rows as a CSV file."""
        if excel.openpyxl:
            self._excel_and_csv_agree()
        if excel.xlrd_xlsx:
            with patch.object(excel, "openpyxl", None):
                self._excel_and_csv_agree()
        # Only Odoo 17 on Python 3.12 or later comes without a reader.
        self.assertTrue(excel.can_read() or (compat.ODOO_MAJOR == 17 and sys.version_info >= (3, 12)))

    def test_no_excel_reader(self):
        """Without one, an Excel file gets a clear answer and CSV still works."""
        with patch.object(excel, "openpyxl", None), patch.object(excel, "xlrd_xlsx", None):
            with self.assertRaisesRegex(UserError, "CSV"):
                self.load([["N-9", "Pump"]], head=["Part Number", "Name"], kind="xlsx")
            wizard = self.load([["N-9", "Pump"]], head=["Part Number", "Name"], kind="csv")
            wizard.action_import()
        self.assertEqual(self.part("N-9").name, "Pump")

    def test_template(self):
        """The empty spreadsheet we hand out is understood by the import."""
        data = template_file()
        self.assertEqual(data[:2], b"PK")
        if excel.can_read():
            rows, unused, problems = self.env["parts.import"].create({"file": base64.b64encode(data).decode(), "shop_id": self.shop.id})._read()
            self.assertEqual((len(rows), len(rows[0][1]), unused, problems), (2, len(COLUMNS), [], []))

    def test_csv_and_vehicles_only(self):
        wizard = self.load([["Vega", "Mira", "1.0"], ["Vega", "Mira", "1.2"]], head=["Make", "Model", "Engine"], kind="csv")
        self.assertEqual(wizard.vehicle_count, 4)
        wizard.action_import()
        self.assertEqual(len(self.env["parts.model"].search([("name", "=", "Mira")]).engine_ids), 2)

    def test_wrong_files(self):
        for head, rows in ((["Something"], [["x"]]), (HEAD, [])):
            with self.assertRaises(UserError):
                self.load(rows, head=head)
        for data in (b"\xd0\xcf\x11\xe0old", b"PKnot really", b"\x00\x01"):
            wizard = self.env["parts.import"].create({"file": base64.b64encode(data).decode(), "shop_id": self.shop.id})
            with self.assertRaises(UserError):
                wizard.action_check()
        with self.assertRaises(AccessError):
            self.env(user=self.seller)["parts.import"].create({})

    def test_cells(self):
        self.assertEqual([amount(t) for t in ("1234.5", "1,234.50", "1.234,50", "12,5", "1 200")], [1234.5, 1234.5, 1234.5, 12.5, 1200])
        for text in ("1,234", "abc", ""):
            with self.assertRaises(BadCell):
                amount(text)
        self.assertEqual((cell_text(90915.0), cell_text(None), cell_text(True)), ("90915", "", "yes"))
        with self.assertRaises(BadCell):
            cell_text(datetime.datetime(2026, 5, 3))
        with self.assertRaises(BadCell):
            cell_text(1.2345e17)
