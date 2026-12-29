# -*- coding: utf-8 -*-
import io

import xlsxwriter

from odoo import http
from odoo.http import request

from ..wizard.parts_import import COLUMNS

EXAMPLE = [
    {"number": "EX-1001", "name": "Brake pads, front (example, delete me)", "brand": "Example Brand", "price": 45, "cost": 28, "stock": 6, "shelf": "B-04", "min": 2, "max": 8,
     "original": "00000-11111; 00000-11112", "other": "XB 220", "replaced": "00000-00999", "warranty": 6, "make": "Example Make", "model": "Example Model",
     "engine": "1.4 petrol", "from": 2015, "to": 2019, "position": "Front"},
    {"number": "EX-1001", "make": "Example Make", "model": "Another Model", "from": 2016},
]


def template_file():
    """An empty spreadsheet with the headings the import knows, and two example rows that are clearly not real."""
    out = io.BytesIO()
    book = xlsxwriter.Workbook(out, {"in_memory": True})
    # Text format keeps the leading zeros of part numbers.
    bold, text_format = book.add_format({"bold": True}), book.add_format({"num_format": "@"})
    sheet = book.add_worksheet("Parts")
    for column, (key, label, _names, _help) in enumerate(COLUMNS):
        sheet.set_column(column, column, max(12, len(label) + 3), text_format if key in ("number", "barcode", "original", "other", "replaced", "replaced_by") else None)
        sheet.write_string(0, column, label, bold)
        for line, row in enumerate(EXAMPLE, 1):
            if row.get(key) is not None:
                sheet.write(line, column, row[key])
    sheet.freeze_panes(1, 1)
    about = book.add_worksheet("Columns")
    about.set_column(0, 0, 22)
    about.set_column(1, 1, 100)
    for line, (_key, label, _names, text) in enumerate(COLUMNS):
        about.write_string(line, 0, label)
        about.write_string(line, 1, text)
    book.close()
    return out.getvalue()


class PartsTemplate(http.Controller):

    @http.route("/scidecs_spare_parts/template", type="http", auth="user", methods=["GET"])
    def template(self, **_kw):
        if not request.env["parts.shop"]._is_manager():
            return request.not_found()
        return request.make_response(template_file(), headers=[
            ("Content-Type", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
            ("Content-Disposition", 'attachment; filename="spare_parts_import.xlsx"')])
