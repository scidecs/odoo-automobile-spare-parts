# -*- coding: utf-8 -*-
"""Rows of an .xlsx file. Odoo 18 and later bring openpyxl. Odoo 17 does not: on Python below 3.12 it brings an xlrd that reads .xlsx,
on later versions nothing that does. CSV files need none of this."""
import datetime
import io

try:
    import openpyxl
except ImportError:
    openpyxl = None
try:
    import xlrd
    from xlrd import xlsx as xlrd_xlsx  # gone since xlrd 2
except ImportError:
    xlrd = xlrd_xlsx = None
else:
    from lxml import etree
    # This old xlrd expects methods that Python 3.9 removed from its XML reader.
    xlrd_xlsx.ET = etree
    xlrd_xlsx.ET_has_iterparse = True
    xlrd_xlsx.Element_has_iter = True


def can_read():
    return bool(openpyxl or xlrd_xlsx)


def rows(data):
    """The rows of the first sheet, with numbers, texts, dates and yes/no as Python values."""
    if openpyxl:
        yield from openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True).worksheets[0].iter_rows(values_only=True)
        return
    book = xlrd.open_workbook(file_contents=data)
    sheet = book.sheet_by_index(0)
    for number in range(sheet.nrows):
        yield tuple(_value(cell, book.datemode) for cell in sheet.row(number))


def _value(cell, datemode):
    if cell.ctype in (xlrd.XL_CELL_EMPTY, xlrd.XL_CELL_BLANK):
        return None
    if cell.ctype == xlrd.XL_CELL_DATE:
        try:
            return xlrd.xldate.xldate_as_datetime(cell.value, datemode)
        except (ValueError, OverflowError):
            return datetime.datetime.min
    if cell.ctype == xlrd.XL_CELL_BOOLEAN:
        return bool(cell.value)
    if cell.ctype == xlrd.XL_CELL_ERROR:
        return xlrd.error_text_from_code.get(cell.value, "#ERROR")
    return cell.value
