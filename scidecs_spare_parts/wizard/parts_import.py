# -*- coding: utf-8 -*-
import base64
import csv
import datetime
import io
import re

from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError

from ..models.compat import storable_values
from ..models.parts_number import number_key
from ..models.parts_vehicle import FIRST_YEAR
from . import excel

MAX_ROWS = 20000
MAX_BYTES = 15 * 1024 * 1024
SHOWN = 200
BATCH = 500

# key, heading in the template, other headings understood, explanation
COLUMNS = [
    ("number", "Part Number", "code internal reference reference sku partno partnumber number itemcode", "Your number of the part. Rows with the same number belong to one part."),
    ("name", "Name", "description partname productname title", "Needed for a new part."),
    ("brand", "Brand", "manufacturer partbrand", "Brand of the part."),
    ("barcode", "Barcode", "ean ean13 upc", ""),
    ("category", "Category", "productcategory group partgroup", "A product category. Made when it does not exist."),
    ("price", "Price", "salesprice listprice sellingprice retailprice mrp", "Sales price, for example 1234.50."),
    ("cost", "Cost", "costprice purchaseprice buyingprice", "Cost for one."),
    ("stock", "In Stock", "stock onhand quantity qty quantityonhand", "Opening stock. Used for new parts only."),
    ("shelf", "Shelf", "location bin rack", "Where it lies in this shop."),
    ("min", "Minimum", "min minqty minimumstock reorderlevel", "Below this it is on the reorder list."),
    ("max", "Order Up To", "max maxqty maximum maximumstock", ""),
    ("original", "Original Numbers", "oem oemnumber oemnumbers oe oenumber originalnumber", "One or more, with ; between them."),
    ("other", "Other Brand Numbers", "alternative alternatives alternativenumbers crossreference crossreferences interchange", "One or more, with ; between them."),
    ("replaced", "Replaced Numbers", "oldnumber oldnumbers superseded supersedednumbers supersedes", "Old numbers this part replaces, with ; between them."),
    ("replaced_by", "Replaced By", "supersededby newnumber", "Part number to sell instead of this one."),
    ("deposit", "Core Deposit", "core corecharge corevalue deposit", "Per piece."),
    ("warranty", "Warranty Months", "warranty", "Whole months."),
    ("universal", "Fits Every Vehicle", "universal", "yes or no."),
    ("make", "Make", "vehiclemake carmake", "Make of the vehicle it fits. One vehicle in each row."),
    ("model", "Model", "vehiclemodel carmodel", "Empty: every model of the make."),
    ("engine", "Engine", "engineorversion version variant enginecode", "Empty: every engine."),
    ("from", "From Year", "yearfrom fromyear startyear", ""),
    ("to", "To Year", "yearto toyear endyear", ""),
    ("position", "Position", "side axle", "For example front, rear left."),
    ("note", "Fitment Note", "note remarks fitmentnotes", ""),
]
PART_FIELDS = ("name", "brand", "barcode", "category", "price", "cost", "stock", "shelf", "min", "max", "replaced_by", "deposit", "warranty", "universal")
AMOUNTS = ("price", "cost", "stock", "min", "max", "deposit")
WHOLE = ("warranty", "from", "to")
MANY = {"original": "original", "other": "alternative", "replaced": "replaced"}


class BadCell(Exception):
    pass


def heading(text):
    return re.sub(r"[\W_]", "", str(text or "")).lower()


HEADINGS = {}
for _key, _label, _names, _help in COLUMNS:
    for _name in [heading(_label)] + _names.split():
        HEADINGS.setdefault(_name, _key)


def cell_text(value):
    """A cell as the person sees it: 90915.0 is the part number 90915."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, (datetime.date, datetime.time)):
        raise BadCell("date")
    if isinstance(value, float):
        if abs(value) >= 1e15:
            raise BadCell("too_long")
        return "%d" % value if value == int(value) else repr(value)
    if isinstance(value, int) and abs(value) >= 10 ** 15:
        raise BadCell("too_long")
    return str(value).strip()


def amount(text):
    """1234.5, 1,234.50 and 1.234,50 are clear; 1,234 is not, and is refused."""
    text = re.sub(r"[\s\u00a0\u202f']", "", text)
    if re.fullmatch(r"-?\d+(\.\d+)?", text):
        return float(text)
    if re.fullmatch(r"-?\d{1,3}(,\d{3})+\.\d+", text):
        return float(text.replace(",", ""))
    if re.fullmatch(r"-?\d{1,3}(\.\d{3})+,\d+", text):
        return float(text.replace(".", "").replace(",", "."))
    if re.fullmatch(r"-?\d+,\d{1,2}", text):
        return float(text.replace(",", "."))
    raise BadCell("amount")


class PartsImport(models.TransientModel):
    _name = "parts.import"
    _description = "Import parts from a spreadsheet"

    file = fields.Binary(string="Spreadsheet", attachment=False)
    filename = fields.Char()
    shop_id = fields.Many2one("parts.shop", required=True, default=lambda self: self.env["parts.shop"]._get()[:1],
                              help="Shelf, minimum and opening stock are for this shop.")
    state = fields.Selection([("start", "Choose"), ("checked", "Checked"), ("done", "Imported")], default="start", readonly=True)
    row_count = fields.Integer(string="Rows Read", readonly=True)
    new_count = fields.Integer(string="New Parts", readonly=True)
    update_count = fields.Integer(string="Parts to Update", readonly=True)
    vehicle_count = fields.Integer(string="New Makes, Models and Engines", readonly=True)
    fitment_count = fields.Integer(string="New Vehicle Lines", readonly=True)
    number_count = fields.Integer(string="New Numbers", readonly=True)
    problem_count = fields.Integer(string="Rows With a Problem", readonly=True)
    skipped_count = fields.Integer(string="Parts Left Out", readonly=True)
    unused = fields.Char(string="Columns Not Used", readonly=True)
    problem_ids = fields.One2many("parts.import.problem", "import_id", string="Problems", readonly=True)

    @api.model
    def _need_manager(self):
        if not self.env["parts.shop"]._is_manager():
            raise AccessError(self.env._("Only a spare parts manager can import parts."))

    # ------------------------------------------------------------------ reading
    def _content(self):
        self.ensure_one()
        value = self.file
        if not value:
            raise UserError(self.env._("Choose a spreadsheet first."))
        data = value.content if hasattr(value, "content") else base64.b64decode(value)
        if len(data) > MAX_BYTES:
            raise UserError(self.env._("The file is larger than 15 MB. Split it."))
        return data

    def _raw_rows(self):
        data = self._content()
        if data[:2] == b"PK":
            if not excel.can_read():
                raise UserError(self.env._("Excel files can't be read on this server. In Excel, choose Save As and CSV, and import that file. "
                                           "To read Excel files too, the server needs the Python library openpyxl."))
            try:
                yield from excel.rows(data)
            except (UserError, GeneratorExit):
                raise
            except Exception as error:
                raise UserError(self.env._("This Excel file can't be read. Save it again as .xlsx or .csv.")) from error
            return
        if data[:4] == b"\xd0\xcf\x11\xe0":
            raise UserError(self.env._("This is an old Excel file. Save it as .xlsx or .csv."))
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = data.decode("cp1252", errors="replace")
        if "\x00" in text:
            raise UserError(self.env._("Choose an .xlsx or .csv file."))
        first = text.split("\n", 1)[0]
        delimiter = max(",;\t", key=first.count)
        yield from csv.reader(io.StringIO(text, newline=""), delimiter=delimiter)

    def _read(self):
        """([(row number, {key: text})], [headings not used])"""
        rows = self._raw_rows()
        head = next(rows, None)
        if not head:
            raise UserError(self.env._("The file is empty."))
        columns, unused = {}, []
        for index, title in enumerate(head):
            key = HEADINGS.get(heading(title))
            if key and key not in columns.values():
                columns[index] = key
            elif heading(title):
                unused.append(str(title).strip())
        if not {"number", "make"} & set(columns.values()):
            raise UserError(self.env._("The first row needs a heading such as Part Number or Make. Download the empty spreadsheet to see all headings."))
        out, problems = [], []
        for line, row in enumerate(rows, 2):
            values = {}
            for index, key in columns.items():
                try:
                    values[key] = cell_text(row[index]) if index < len(row) else ""
                except BadCell as error:
                    problems.append((line, self.env._("Excel has turned the cell in %s into a date. Format the column as text and type it again.", self._label(key)) if error.args == ("date",) else self.env._("The number in %s is too long for a number cell, and Excel has changed it. Format the column as text and type it again.", self._label(key))))
            if any(values.values()):
                out.append((line, values))
            if len(out) > MAX_ROWS:
                raise UserError(self.env._("The file has more than %s rows. Split it.", MAX_ROWS))
        if not out:
            raise UserError(self.env._("There are no rows under the headings."))
        return out, unused, problems

    # ------------------------------------------------------------------ checking
    def _label(self, key):
        return next(label for name, label, _names, _help in COLUMNS if name == key)

    def _plan(self):
        """Everything the file asks for, checked against itself and against Odoo. Saves nothing."""
        self.ensure_one()
        rows, unused, problems = self._read()
        parts, vehicles, bad = {}, [], {line for line, _text in problems}

        def wrong(line, text):
            problems.append((line, text))
            bad.add(line)

        for line, raw in rows:
            values = {}
            for key, text in raw.items():
                if not text:
                    continue
                try:
                    if key in AMOUNTS:
                        values[key] = amount(text)
                        if values[key] < 0:
                            wrong(line, self.env._("%s can't be negative.", self._label(key)))
                    elif key in WHOLE:
                        number = amount(text)
                        if number != int(number):
                            raise BadCell
                        values[key] = int(number)
                    elif key == "universal":
                        word = text.lower()
                        if word not in ("yes", "y", "true", "1", "x", "no", "n", "false", "0"):
                            wrong(line, self.env._("Fits Every Vehicle must be yes or no, not %s.", text))
                        values[key] = word in ("yes", "y", "true", "1", "x")
                    elif key in MANY:
                        values[key] = [n.strip() for n in re.split(r"[;|\n]", text) if number_key(n)]
                    else:
                        values[key] = text
                except BadCell:
                    wrong(line, self.env._("%(column)s: %(text)s is not clear. Write it like 1234.50.", column=self._label(key), text=text))
            last_year = fields.Date.today().year + 3
            for key in ("from", "to"):
                if key in values and not FIRST_YEAR <= values[key] <= last_year:
                    wrong(line, self.env._("%s is not a possible year.", values[key]))
            if values.get("from") and values.get("to") and values["from"] > values["to"]:
                wrong(line, self.env._("From Year is after To Year."))
            if values.get("warranty", 0) < 0:
                wrong(line, self.env._("%s can't be negative.", self._label("warranty")))
            if values.get("model") and not values.get("make"):
                wrong(line, self.env._("A model needs its make."))
            if values.get("engine") and not values.get("model"):
                wrong(line, self.env._("An engine needs its model."))
            if not values.get("make") and any(values.get(k) for k in ("from", "to", "position", "note")):
                wrong(line, self.env._("Years, position and note need a make."))
            vehicle = tuple(values.get(k, "") for k in ("make", "model", "engine"))
            key = number_key(values.get("number"))
            if not key:
                if values.get("number") or any(k in values for k in PART_FIELDS + tuple(MANY)):
                    wrong(line, self.env._("The part number is missing."))
                elif vehicle[0] and line not in bad:
                    vehicles.append(vehicle)
                elif line not in bad:
                    wrong(line, self.env._("The row has neither a part number nor a make."))
                continue
            part = parts.setdefault(key, {"number": values["number"], "lines": [], "values": {}, "from": {}, "numbers": {}, "fits": []})
            part["lines"].append(line)
            for name in PART_FIELDS:
                if name not in values:
                    continue
                if name in part["values"] and part["values"][name] != values[name]:
                    wrong(line, self.env._("%(column)s differs from row %(row)s of the same part.", column=self._label(name), row=part["from"][name]))
                else:
                    part["values"][name] = values[name]
                    part["from"].setdefault(name, line)
            for column, kind in MANY.items():
                for number in values.get(column, []):
                    if number_key(number) != key:
                        part["numbers"].setdefault(number_key(number), (number, kind))
            if vehicle[0]:
                fit = vehicle + (values.get("from", 0), values.get("to", 0), values.get("position", ""), values.get("note", ""))
                if fit not in part["fits"]:
                    part["fits"].append(fit)

        # against Odoo
        company = self.shop_id.company_id
        Product = self.env["product.product"].with_company(company)
        mine = ["|", ("company_id", "=", False), ("company_id", "=", company.id)]
        found = {}
        for product in Product.with_context(active_test=False).search([("parts_key", "in", list(parts))] + mine):
            found.setdefault(product.parts_key, Product.browse())
            found[product.parts_key] |= product
        codes = {part["values"]["barcode"]: key for key, part in parts.items() if part["values"].get("barcode")}
        taken = {p.barcode: p for p in Product.with_context(active_test=False).search([("barcode", "in", list(codes))] + mine)} if codes else {}
        targets = {number_key(part["values"]["replaced_by"]) for part in parts.values() if part["values"].get("replaced_by")}
        known_targets = set(Product.search([("parts_key", "in", list(targets))] + mine).mapped("parts_key")) if targets else set()
        for key, part in parts.items():
            line, values = part["lines"][0], part["values"]
            products = found.get(key, Product.browse())
            active = products.filtered("active") or products
            if len(active) > 1:
                wrong(line, self.env._("%s parts in Odoo have the number %s. Clear that up first.") % (len(active), part["number"]))
            part["product"] = active[:1]
            if not part["product"] and not values.get("name"):
                wrong(line, self.env._("%s is new and needs a name.", part["number"]))
            code = values.get("barcode")
            if code and (codes[code] != key or (code in taken and taken[code] != part["product"])):
                wrong(line, self.env._("The barcode %s belongs to another part.", code))
            place = part["product"] and self.env["parts.place"].search([("product_id", "=", part["product"].id), ("shop_id", "=", self.shop_id.id)], limit=1)
            low, high = values.get("min", place.min_qty if place else 0), values.get("max", place.max_qty if place else 0)
            if high and high < low:
                wrong(line, self.env._("Order Up To is less than Minimum."))
            if values.get("replaced_by"):
                target = number_key(values["replaced_by"])
                if target == key:
                    wrong(line, self.env._("A part can't be replaced by itself."))
                elif target not in parts and target not in known_targets:
                    wrong(line, self.env._("Replaced By: %s is neither in the file nor in Odoo.", values["replaced_by"]))
        good = {key: part for key, part in parts.items() if not bad.intersection(part["lines"])}
        # A part whose replacement is left out can't be linked.
        for key in [k for k, p in good.items() if p["values"].get("replaced_by") and number_key(p["values"]["replaced_by"]) not in known_targets]:
            target = number_key(good[key]["values"]["replaced_by"])
            if target not in good:
                wrong(good[key]["lines"][0], self.env._("Replaced By: %s has a problem of its own, so this part is imported without the link.", good[key]["values"]["replaced_by"]))
                good[key]["values"].pop("replaced_by")
        return {"rows": len(rows), "unused": unused, "problems": sorted(set(problems)), "bad": bad, "parts": good, "left_out": len(parts) - len(good), "vehicles": vehicles}

    def _existing(self, plan):
        """Makes, models and engines by their names in small letters."""
        makes = {m.name.lower(): m for m in self.env["parts.make"].with_context(active_test=False).search([])}
        models_ = {(m.make_id.id, m.name.lower()): m for m in self.env["parts.model"].with_context(active_test=False).search([])}
        engines = {(e.model_id.id, e.name.lower()): e for e in self.env["parts.engine"].with_context(active_test=False).search([])}
        return makes, models_, engines

    def _new_vehicles(self, plan):
        makes, models_, engines = self._existing(plan)
        new = set()
        for make, model, engine in plan["vehicles"] + [fit[:3] for part in plan["parts"].values() for fit in part["fits"]]:
            m = makes.get(make.lower())
            if not m:
                new.add((make.lower(),))
            if model:
                known = m and models_.get((m.id, model.lower()))
                if not known:
                    new.add((make.lower(), model.lower()))
                if engine and not (known and engines.get((known.id, engine.lower()))):
                    new.add((make.lower(), model.lower(), engine.lower()))
        return len(new)

    @staticmethod
    def _fit_key(make, model, engine, first, last, position, note):
        return (make.lower(), (model or "").lower(), (engine or "").lower(), first or 0, last or 0, (position or "").lower(), (note or "").lower())

    def _missing(self, part):
        """(numbers, fits) of a part in the file that Odoo does not have yet."""
        template = part["product"].product_tmpl_id
        keys = set(template.parts_number_ids.mapped("key"))
        numbers = [value for key, value in part["numbers"].items() if key not in keys]
        have = {self._fit_key(f.make_id.name, f.model_id.name, f.engine_id.name, f.year_from, f.year_to, f.position, f.note) for f in template.parts_fitment_ids}
        fits, seen = [], set(have)
        for fit in part["fits"]:
            key = self._fit_key(*fit)
            if key not in seen:
                seen.add(key)
                fits.append(fit)
        return numbers, fits

    def _show(self):
        return {"type": "ir.actions.act_window", "name": self.env._("Import Parts"), "res_model": self._name, "res_id": self.id, "view_mode": "form",
                "views": [(False, "form")], "target": "new"}

    def action_check(self):
        self.ensure_one()
        self._need_manager()
        plan = self._plan()
        missing = [self._missing(part) for part in plan["parts"].values()]
        self.problem_ids.unlink()
        self.write({
            "state": "checked", "row_count": plan["rows"], "unused": ", ".join(plan["unused"]) or False, "problem_count": len(plan["bad"]),
            "new_count": sum(not part["product"] for part in plan["parts"].values()), "update_count": sum(bool(part["product"]) for part in plan["parts"].values()),
            "number_count": sum(len(numbers) for numbers, _fits in missing), "fitment_count": sum(len(fits) for _numbers, fits in missing),
            "vehicle_count": self._new_vehicles(plan), "skipped_count": plan["left_out"],
            "problem_ids": [(0, 0, {"row": line, "text": text}) for line, text in plan["problems"][:SHOWN]]})
        return self._show()

    # ------------------------------------------------------------------ saving
    def action_import(self):
        """Reads and checks the file again, because Odoo may have changed since the check, and saves the good parts."""
        self.ensure_one()
        self._need_manager()
        if self.state != "checked":
            raise UserError(self.env._("Check the file first."))
        plan = self._plan()
        if not plan["parts"] and not plan["vehicles"]:
            raise UserError(self.env._("There is nothing to import."))
        vehicle = self._make_vehicles(plan)
        self._save_parts(plan, vehicle)
        self.write({"state": "done"})
        return self._show()

    def _make_vehicles(self, plan):
        """Makes what is missing; returns a function from names to records."""
        makes, models_, engines = self._existing(plan)

        def vehicle(make, model, engine):
            m = makes.get(make.lower())
            if not m:
                m = makes[make.lower()] = self.env["parts.make"].create({"name": make})
            o = e = False
            if model:
                o = models_.get((m.id, model.lower()))
                if not o:
                    o = models_[(m.id, model.lower())] = self.env["parts.model"].create({"name": model, "make_id": m.id})
                if engine:
                    e = engines.get((o.id, engine.lower()))
                    if not e:
                        e = engines[(o.id, engine.lower())] = self.env["parts.engine"].create({"name": engine, "model_id": o.id})
            return m.id, o.id if o else False, e.id if e else False
        for names in plan["vehicles"]:
            vehicle(*names)
        return vehicle

    def _named(self, model, names, field="name"):
        """{name in small letters: id}, making what is missing."""
        have = {(r[field] or "").lower(): r.id for r in self.env[model].with_context(active_test=False).search([])}
        for name in names:
            if name.lower() not in have:
                have[name.lower()] = self.env[model].create({"name": name}).id
        return have

    def _categories(self, names):
        """A path such as Brakes / Pads makes each level."""
        have = {}
        for category in self.env["product.category"].search([]):
            have.setdefault(category.complete_name.lower(), category.id)
            have.setdefault(category.name.lower(), category.id)
        for name in names:
            parent, path = False, ""
            if name.lower() in have:
                continue
            for level in [part.strip() for part in name.split("/") if part.strip()]:
                path = "%s / %s" % (path, level) if path else level
                if path.lower() not in have:
                    have[path.lower()] = self.env["product.category"].create({"name": level, "parent_id": parent}).id
                parent = have[path.lower()]
            have[name.lower()] = parent
        return have

    def _save_parts(self, plan, vehicle):
        parts, company = plan["parts"], self.shop_id.company_id
        wanted = lambda name: list(dict.fromkeys(p["values"][name] for p in parts.values() if p["values"].get(name)))
        brands, categories = self._named("parts.brand", wanted("brand")), self._categories(wanted("category"))
        Product = self.env["product.product"].with_company(company).with_context(tracking_disable=True)
        simple = {"name": "name", "barcode": "barcode", "price": "list_price", "cost": "standard_price", "deposit": "parts_core_amount",
                  "warranty": "parts_warranty_months", "universal": "parts_universal"}
        new = []
        for key, part in parts.items():
            values, vals = part["values"], {}
            for name, field in simple.items():
                if name in values:
                    vals[field] = values[name]
            if values.get("brand"):
                vals["parts_brand_id"] = brands[values["brand"].lower()]
            if values.get("category"):
                vals["categ_id"] = categories[values["category"].lower()]
            numbers, fits = self._missing(part)
            if numbers:
                vals["parts_number_ids"] = [(0, 0, {"name": number, "kind": kind}) for number, kind in numbers]
            if fits:
                lines = []
                for fit in fits:
                    make_id, model_id, engine_id = vehicle(*fit[:3])
                    lines.append((0, 0, {"make_id": make_id, "model_id": model_id, "engine_id": engine_id, "year_from": fit[3], "year_to": fit[4],
                                         "position": fit[5] or False, "note": fit[6] or False}))
                vals["parts_fitment_ids"] = lines
            if part["product"]:
                product = part["product"].with_context(tracking_disable=True)
                vals = {field: value for field, value in vals.items() if isinstance(value, list) or (
                    product[field].id if field in ("parts_brand_id", "categ_id") else product[field]) != value}
                if vals:
                    product.write(vals)
            else:
                new.append((key, dict(storable_values(self.env), default_code=part["number"], invoice_policy="delivery", **vals)))
        added = {}
        for start in range(0, len(new), BATCH):
            some = new[start:start + BATCH]
            for (key, _vals), product in zip(some, Product.create([vals for _key, vals in some])):
                added[key] = parts[key]["product"] = product
        # links between parts, now that all of them exist
        targets = {number_key(p["values"]["replaced_by"]) for p in parts.values() if p["values"].get("replaced_by")}
        by_key = {p.parts_key: p for p in Product.search([("parts_key", "in", list(targets)), "|", ("company_id", "=", False), ("company_id", "=", company.id)])}
        for part in parts.values():
            if part["values"].get("replaced_by"):
                part["product"].product_tmpl_id.parts_replaced_by_id = by_key[number_key(part["values"]["replaced_by"])].product_tmpl_id
        self._save_places(parts)
        self._save_stock({key: part for key, part in parts.items() if key in added})

    def _save_places(self, parts):
        Place = self.env["parts.place"]
        have = {p.product_id.id: p for p in Place.search([("shop_id", "=", self.shop_id.id), ("product_id", "in", [p["product"].id for p in parts.values()])])}
        new = []
        for part in parts.values():
            vals = {field: part["values"][name] for name, field in (("shelf", "shelf"), ("min", "min_qty"), ("max", "max_qty")) if name in part["values"]}
            if not vals:
                continue
            if part["product"].id in have:
                have[part["product"].id].write(vals)
            else:
                new.append(dict(vals, product_id=part["product"].id, product_tmpl_id=part["product"].product_tmpl_id.id, shop_id=self.shop_id.id))
        Place.create(new)

    def _save_stock(self, parts):
        """Opening stock as an inventory adjustment, for parts made just now."""
        location = self.shop_id.warehouse_id.lot_stock_id
        quants = self.env["stock.quant"].with_company(self.shop_id.company_id).with_context(inventory_mode=True).create([
            {"product_id": part["product"].id, "location_id": location.id, "inventory_quantity": part["values"]["stock"]}
            for part in parts.values() if part["values"].get("stock")])
        if quants:
            quants.action_apply_inventory()

    def action_open_parts(self):
        return self.env["ir.actions.act_window"]._for_xml_id("scidecs_spare_parts.action_parts_product")

    def action_again(self):
        self.ensure_one()
        self.problem_ids.unlink()
        self.write({"state": "start", "file": False, "filename": False})
        return self._show()

    def action_template(self):
        return {"type": "ir.actions.act_url", "url": "/scidecs_spare_parts/template", "target": "self"}


class PartsImportProblem(models.TransientModel):
    _name = "parts.import.problem"
    _description = "Problem in a spreadsheet"
    _order = "row, id"

    import_id = fields.Many2one("parts.import", required=True, ondelete="cascade", index=True)
    row = fields.Integer(required=True)
    text = fields.Char(string="Problem", required=True)
