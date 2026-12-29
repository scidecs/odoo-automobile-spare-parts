# -*- coding: utf-8 -*-
import io

import openpyxl
from openpyxl.styles import Font

from odoo import http
from odoo.http import request

from ..wizard.parts_import import COLUMNS

EXAMPLE = [
    {"number": "EX-1001", "name": "Brake pads, front (example, delete me)", "brand": "Example Brand", "price": 45, "cost": 28, "stock": 6, "shelf": "B-04", "min": 2, "max": 8,
     "original": "00000-11111; 00000-11112", "other": "XB 220", "replaced": "00000-00999", "warranty": 6, "make": "Example Make", "model": "Example Model",
     "engine": "1.4 petrol", "from": 2015, "to": 2019, "position": "Front"},
    {"number": "EX-1001", "make": "Example Make", "model": "Another Model", "from": 2016},
]


class PartsTemplate(http.Controller):

    @http.route("/scidecs_spare_parts/template", type="http", auth="user", methods=["GET"])
    def template(self, **_kw):
        """An empty spreadsheet with the headings the import knows, and two example rows that are clearly not real."""
        if not request.env["parts.shop"]._is_manager():
            return request.not_found()
        book = openpyxl.Workbook()
        sheet = book.active
        sheet.title = "Parts"
        sheet.append([label for _key, label, _names, _help in COLUMNS])
        for cell in sheet[1]:
            cell.font = Font(bold=True)
            sheet.column_dimensions[cell.column_letter].width = max(12, len(cell.value) + 3)
        for row in EXAMPLE:
            sheet.append([row.get(key) for key, _label, _names, _help in COLUMNS])
        # Text format keeps the leading zeros of part numbers.
        for column, (key, _label, _names, _help) in enumerate(COLUMNS, 1):
            if key in ("number", "barcode", "original", "other", "replaced", "replaced_by"):
                for line in range(2, 2000):
                    sheet.cell(line, column).number_format = "@"
        sheet.freeze_panes = "B2"
        about = book.create_sheet("Columns")
        for _key, label, _names, text in COLUMNS:
            about.append([label, text])
        about.column_dimensions["A"].width, about.column_dimensions["B"].width = 22, 100
        out = io.BytesIO()
        book.save(out)
        return request.make_response(out.getvalue(), headers=[
            ("Content-Type", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
            ("Content-Disposition", 'attachment; filename="spare_parts_import.xlsx"')])
