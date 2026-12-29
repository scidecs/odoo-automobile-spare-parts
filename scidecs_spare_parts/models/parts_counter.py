# -*- coding: utf-8 -*-
import hashlib

from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError

from .compat import compare_qty, in_warehouse, is_stocked, is_tracked
from .parts_number import number_key, plain
from .parts_vehicle import years_text

PAGE = 40
MAX_LINES = 200


class UndoOrder(Exception):
    """Leaves the savepoint in which the amounts of a cart are worked out."""


def like(text):
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


class PartsCounter(models.AbstractModel):
    """What the counter screen asks for. Every method runs with the rights of the user."""
    _name = "parts.counter"
    _description = "Spare parts counter"

    # ------------------------------------------------------------------ start
    @api.model
    def _shop(self, shop_id=None):
        shops = self.env["parts.shop"]
        shops._need_seller()
        mine = shops._get()
        shop = mine.filtered(lambda s: s.id == int(shop_id))[:1] if shop_id else mine[:1]
        if not shop:
            raise UserError(self.env._("There is no shop for %s yet. A manager adds one under Settings.", self.env.company.name))
        return shop

    @api.model
    def get_data(self, shop_id=None):
        self.env["parts.shop"]._need_seller()
        shops = self.env["parts.shop"]._get()
        manager = self.env["parts.shop"]._is_manager()
        if not shops:
            return {"shops": [], "manager": manager}
        shop = shops.filtered(lambda s: s.id == shop_id)[:1] or shops[:1]
        if not shop.journal_ids and not self.env["sale.order"].sudo().search_count([("parts_shop_id", "=", shop.id)], limit=1):
            # The counter was opened before the chart of accounts was set up.
            shop.sudo()._fill_in()
        product = self.env["product.product"]
        return {
            "shop_id": shop.id, "shops": [{"id": s.id, "name": s.name} for s in shops], "manager": manager,
            "max_discount": 100 if manager else shop.max_discount,
            "has_parts": bool(product.search([("sale_ok", "=", True), ("type", "!=", "service")], limit=1)),
            "journals": [{"id": j.id, "name": j.name} for j in shop.journal_ids],
            "reasons": [{"id": r.id, "name": r.name} for r in self.env["parts.lost.reason"].search([])],
            "makes": [{"id": m.id, "name": m.name} for m in self.env["parts.make"].search([])],
            "customer": self._customer(shop.walkin_partner_id, shop), "walkin_id": shop.walkin_partner_id.id,
            "cores": self.env["parts.core"].search_count([("state", "=", "open"), ("shop_id", "=", shop.id)]),
            "claims": self.env["parts.return"].search_count([("state", "=", "draft"), ("shop_id", "=", shop.id)]),
        }

    @api.model
    def get_models(self, make_id):
        self.env["parts.shop"]._need_seller()
        return [{"id": m.id, "name": m.name, "years": years_text(m.year_from, m.year_to), "year_from": m.year_from, "year_to": m.year_to,
                 "engines": [{"id": e.id, "name": e.name} for e in m.engine_ids]}
                for m in self.env["parts.model"].search([("make_id", "=", int(make_id))])]

    # ------------------------------------------------------------------ customers
    @api.model
    def _pricelist(self, partner, shop):
        return partner.with_company(shop.company_id).property_product_pricelist

    @api.model
    def _currency(self, partner, shop):
        return self._pricelist(partner, shop).currency_id or shop.company_id.currency_id

    @api.model
    def _customer(self, partner, shop):
        currency, pricelist = self._currency(partner, shop), self._pricelist(partner, shop)
        # Only a price level of its own is worth a word at the counter.
        special = pricelist and pricelist != self._pricelist(shop.walkin_partner_id, shop)
        return {"id": partner.id, "name": partner.display_name, "phone": partner.phone or "", "pricelist": pricelist.name if special else "",
                "currency": {"symbol": currency.symbol, "after": currency.position == "after", "digits": currency.decimal_places}}

    @api.model
    def find_customers(self, text, shop_id=None):
        shop, text = self._shop(shop_id), (text or "").strip()
        if len(text) < 2:
            return []
        domain = ["|", "|", ("name", "ilike", text), ("phone", "ilike", text), ("ref", "=ilike", text)]
        found = self.env["res.partner"].search(domain + ["|", ("company_id", "=", False), ("company_id", "=", shop.company_id.id)], limit=12)
        return [self._customer(partner, shop) for partner in found]

    @api.model
    def add_customer(self, name, phone, shop_id=None):
        shop = self._shop(shop_id)
        if not (name or "").strip():
            raise UserError(self.env._("Type the name of the customer."))
        return self._customer(self.env["res.partner"].create({"name": name.strip(), "phone": (phone or "").strip() or False, "company_id": shop.company_id.id}), shop)

    # ------------------------------------------------------------------ search
    @api.model
    def _vehicle(self, vehicle):
        """Checked numbers of the chosen vehicle, or nothing."""
        out = {key: int((vehicle or {}).get(key) or 0) for key in ("make_id", "model_id", "engine_id", "year")}
        return out if out["make_id"] else {}

    @api.model
    def _vehicle_name(self, vehicle):
        vehicle = self._vehicle(vehicle)
        if not vehicle:
            return ""
        names = [self.env[model].browse(vehicle[key]).exists().name for model, key in (("parts.make", "make_id"), ("parts.model", "model_id")) if vehicle[key]]
        names.append(str(vehicle["year"]) if vehicle["year"] else "")
        names.append(self.env["parts.engine"].browse(vehicle["engine_id"]).exists().name if vehicle["engine_id"] else "")
        return " ".join(name for name in names if name)

    @api.model
    def _fits_sql(self, vehicle):
        """Condition on parts_fitment f. An empty field of a fitment means "all of them"."""
        parts, params = ["f.make_id = %s"], [vehicle["make_id"]]
        for key in ("model_id", "engine_id"):
            if vehicle[key]:
                parts.append("(f.%s IS NULL OR f.%s = %%s)" % (key, key))
                params.append(vehicle[key])
        if vehicle["year"]:
            parts.append("COALESCE(f.year_from, 0) <= %s AND (COALESCE(f.year_to, 0) = 0 OR f.year_to >= %s)")
            params += [vehicle["year"], vehicle["year"]]
        return " AND ".join(parts), params

    @api.model
    def _hits_sql(self, text):
        """(template, product or null, rank) of everything the text may mean. 0 = exactly this number."""
        key, words = number_key(text), [w for w in plain(text).split() if w]
        parts = ["SELECT product_tmpl_id AS tid, id AS pid, 0 AS rank FROM product_product WHERE barcode = %s"]
        params = [text]
        if key:
            parts += ["SELECT product_tmpl_id, id, 0 FROM product_product WHERE parts_key = %s", "SELECT product_tmpl_id, NULL::int, 0 FROM parts_number WHERE key = %s"]
            params += [key, key]
        if len(key) >= 3 and any(c.isdigit() for c in key):
            for rank, pattern in ((1, like(key) + "%"), (2, "%" + like(key) + "%")):
                parts += ["SELECT product_tmpl_id, id, %d FROM product_product WHERE parts_key LIKE %%s" % rank,
                          "SELECT product_tmpl_id, NULL::int, %d FROM parts_number WHERE key LIKE %%s" % rank]
                params += [pattern, pattern]
        if words:
            parts.append("SELECT id, NULL::int, 3 FROM product_template WHERE " + " AND ".join(["parts_text LIKE %s"] * len(words)))
            params += ["%" + like(word) + "%" for word in words]
        return " UNION ALL ".join(parts), params

    @api.model
    def _run_search(self, text, vehicle, category_id, shop, limit):
        """[(product id, rank)] best first, and the categories found."""
        self.env.flush_all()
        companies = shop.company_id.sudo().parent_ids.ids or shop.company_id.ids
        base = """FROM product_product p JOIN product_template t ON t.id = p.product_tmpl_id %s
                  WHERE p.active AND t.active AND t.sale_ok AND t.type NOT IN ('service', 'combo') AND (t.company_id IS NULL OR t.company_id = ANY(%%s))"""
        head, tail = [], [companies]
        if text:
            hits, head = self._hits_sql(text)
            base = base % ("JOIN (%s) h ON h.tid = t.id AND (h.pid IS NULL OR h.pid = p.id)" % hits)
            rank = "min(h.rank)"
        else:
            base, rank = base % "", "0"
        if vehicle:
            condition, params = self._fits_sql(vehicle)
            base += " AND (t.id IN (SELECT f.product_tmpl_id FROM parts_fitment f WHERE %s)%s)" % (condition, " OR t.parts_universal")
            tail += params
        found = "SELECT p.id, t.categ_id, t.parts_universal, t.default_code, %s AS rank %s GROUP BY p.id, t.id" % (rank, base)
        self.env.cr.execute("SELECT categ_id, count(*) FROM (%s) x GROUP BY categ_id ORDER BY 2 DESC LIMIT 12" % found, head + tail)
        categories = self.env.cr.fetchall()
        where = " WHERE categ_id = %s" if category_id else ""
        self.env.cr.execute("SELECT id, rank FROM (%s) x%s ORDER BY rank, parts_universal NULLS FIRST, default_code, id LIMIT %%s" % (found, where),
                            head + tail + ([category_id] if category_id else []) + [limit])
        return self.env.cr.fetchall(), categories

    @api.model
    def find_parts(self, text="", vehicle=None, category_id=None, partner_id=None, shop_id=None):
        """Parts for the counter: the ones asked for, each with what can be sold instead."""
        shop, text, vehicle = self._shop(shop_id), (text or "").strip()[:100], self._vehicle(vehicle)
        partner = self.env["res.partner"].browse(int(partner_id)).exists() if partner_id else shop.walkin_partner_id
        result = {"items": [], "categories": [], "more": False, "beyond": False, "text": text}
        if len(number_key(text)) < 2:
            text = ""
        if not text and not (vehicle and vehicle["model_id"]):
            return result
        rows, categories = self._run_search(text, vehicle, int(category_id or 0), shop, PAGE + 1)
        if not rows and text and vehicle:
            # Nothing listed for this vehicle: show the parts anyway, marked, so nobody sells one by mistake.
            rows, categories = self._run_search(text, {}, int(category_id or 0), shop, PAGE + 1)
            result["beyond"] = bool(rows)
        result["more"] = len(rows) > PAGE
        ranks = dict(rows[:PAGE])
        # The rights of the user decide what is shown.
        allowed = set(self.env["product.product"].search([("id", "in", list(ranks))]).ids)
        products = self.env["product.product"].browse([pid for pid in ranks if pid in allowed])
        others = self._instead(products)
        everything = products.union(*others.values())
        cards = self._cards(everything, partner, shop, vehicle)
        key = number_key(text)
        for product in products:
            card = dict(cards[product.id], matched=self._matched(product, key) if ranks[product.id] <= 2 and key else False)
            card["instead"] = sorted((cards[o.id] for o in others[product.id]), key=lambda c: (not c["successor_of"] == product.product_tmpl_id.id, c["free"] <= 0, c["price"]))
            result["items"].append(card)
        # Exact numbers stay on top, then parts listed for the vehicle, then what is in stock.
        order = {product.id: (ranks[product.id], position) for position, product in enumerate(products)}
        result["items"].sort(key=lambda c: (order[c["id"]][0], c["fit"] == "universal", c["free"] <= 0 and c["stocked"], order[c["id"]][1]))
        names = {c.id: c.name for c in self.env["product.category"].browse([c for c, _n in categories if c]).exists()}
        result["categories"] = [{"id": c, "name": names[c], "count": n} for c, n in categories if c in names]
        return result

    @api.model
    def _instead(self, products):
        """{product id: products to offer instead}: the part that replaces it, and parts sharing a number."""
        linked = products._parts_linked()
        wanted = {}
        for product in products:
            template = product.product_tmpl_id
            last = template._parts_successor() if template.parts_replaced_by_id else self.env["product.template"]
            wanted[product.id] = (last.ids + [i for i in linked[product.id] if i not in last.ids])[:12]
        ids = {i for some in wanted.values() for i in some}
        found = self.env["product.product"].search([("product_tmpl_id", "in", list(ids)), ("sale_ok", "=", True), ("type", "!=", "service")]) if ids else products.browse()
        by_template = {}
        for product in found:
            by_template[product.product_tmpl_id.id] = by_template.get(product.product_tmpl_id.id, products.browse()) | product
        return {pid: products.browse().union(*(by_template.get(i, products.browse()) for i in some)) for pid, some in wanted.items()}

    @api.model
    def _matched(self, product, key):
        """Which number was meant, when it is not the part's own."""
        if product.parts_key and key in product.parts_key:
            return False
        numbers = product.parts_number_ids.filtered(lambda n: key in (n.key or "")).sorted(lambda n: (n.key != key, len(n.key)))
        number = numbers[:1]
        return {"name": number.name, "kind": number.kind, "brand": number.brand or "", "exact": number.key == key} if number else False

    @api.model
    def _cards(self, products, partner, shop, vehicle):
        """What the counter shows of each part, read in one go."""
        if not products:
            return {}
        company = shop.company_id
        products = products.with_company(company)
        prices = self._pricelist(partner, shop)._get_products_price(products, 1.0, currency=self._currency(partner, shop))
        here = {p.id: p.free_qty for p in in_warehouse(products, shop.warehouse_id)}
        warehouses = self.env["parts.shop"]._get(company).warehouse_id - shop.warehouse_id
        away = dict.fromkeys(products.ids, 0)
        for warehouse in warehouses:
            for product in in_warehouse(products, warehouse):
                away[product.id] += max(0, product.free_qty)
        shelves = {p.product_id.id: p.shelf or "" for p in self.env["parts.place"].search([("shop_id", "=", shop.id), ("product_id", "in", products.ids)])}
        fits = {}
        if vehicle:
            condition, params = self._fits_sql(vehicle)
            self.env.cr.execute("SELECT f.id FROM parts_fitment f WHERE f.product_tmpl_id = ANY(%s) AND " + condition + " ORDER BY f.id", [products.product_tmpl_id.ids] + params)
            for fit in self.env["parts.fitment"].browse([row[0] for row in self.env.cr.fetchall()]):
                about = ", ".join(filter(None, (fit.position, "" if vehicle["engine_id"] else fit.engine_id.name,
                                                "" if vehicle["year"] else years_text(fit.year_from, fit.year_to), fit.note)))
                fits.setdefault(fit.product_tmpl_id.id, [])
                if about and about not in fits[fit.product_tmpl_id.id]:
                    fits[fit.product_tmpl_id.id].append(about)
        replaces = {}
        for product in products:
            replaces[product.id] = product.product_tmpl_id.parts_replaced_by_id
        successors = {t.parts_replaced_by_id.id: t.id for t in products.product_tmpl_id if t.parts_replaced_by_id}
        today_currency = self._currency(partner, shop)
        cards = {}
        for product in products:
            template = product.product_tmpl_id
            cards[product.id] = {
                "id": product.id, "code": product.default_code or "", "name": product.with_context(display_default_code=False).display_name,
                "brand": template.parts_brand_id.name or "", "price": prices.get(product.id, 0.0), "unit": product.uom_id.name,
                "free": here.get(product.id, 0.0), "away": away[product.id], "stocked": is_stocked(product), "tracked": is_tracked(product),
                "shelf": shelves.get(product.id, ""),
                "core": product.currency_id._convert(template.parts_core_amount, today_currency, company, fields.Date.context_today(self)) if template.parts_core_amount else 0,
                "warranty": template.parts_warranty_months,
                "fit": ("universal" if template.parts_universal else "yes" if template.id in fits else "no") if vehicle else "",
                "about": "; ".join(fits.get(template.id, [])),
                "replaced_by": template._parts_successor().display_name if replaces[product.id] else "",
                "successor_of": successors.get(template.id, 0),
            }
        return cards

    # ------------------------------------------------------------------ the sale
    @api.model
    def _clean_lines(self, cart, shop):
        """The lines of the cart, checked: nothing from the screen is trusted but part, quantity and discount."""
        limit = 100 if self.env["parts.shop"]._is_manager() else shop.max_discount
        lines = []
        for line in (cart.get("lines") or [])[:MAX_LINES + 1]:
            product = self.env["product.product"].search([("id", "=", int(line["product_id"])), ("sale_ok", "=", True), ("type", "!=", "service")])
            quantity, discount = float(line.get("quantity") or 0), float(line.get("discount") or 0)
            if not product:
                raise UserError(self.env._("A part in the list can no longer be sold. Remove it and search again."))
            if not 0 < quantity < 1000000:
                raise UserError(self.env._("Check the quantity of %s.", product.display_name))
            if not 0 <= discount <= 100:
                raise UserError(self.env._("A discount is between 0 and 100 percent."))
            if discount > limit:
                raise AccessError(self.env._("Your limit is %s percent. A manager can give more.", "%g" % limit))
            lines.append((product, quantity, discount))
        if not lines:
            raise UserError(self.env._("Add a part first."))
        if len(lines) > MAX_LINES:
            raise UserError(self.env._("At most %s lines fit on one sale.", MAX_LINES))
        return lines

    @api.model
    def _order_vals(self, cart, shop):
        partner = self.env["res.partner"].browse(int(cart.get("partner_id") or 0)).exists() or shop.walkin_partner_id
        if partner.company_id and partner.company_id != shop.company_id:
            raise UserError(self.env._("%s is a customer of another company.", partner.display_name))
        return {"partner_id": partner.id, "company_id": shop.company_id.id, "warehouse_id": shop.warehouse_id.id, "parts_shop_id": shop.id,
                "parts_vehicle": self._vehicle_name(cart.get("vehicle")) or False, "user_id": self.env.uid}

    @api.model
    def _fill_order(self, order, lines, shop):
        """Part lines and their deposits. A discount given at the counter comes on top of one from the price list."""
        Line = order.order_line
        for sequence, (product, quantity, discount) in enumerate(lines):
            line = Line.create({"order_id": order.id, "product_id": product.id, "product_uom_qty": quantity, "sequence": 10 + sequence * 2})
            if discount:
                line.discount = 100 - (100 - line.discount) * (100 - discount) / 100
            if product.parts_core_amount > 0:
                Line.create(dict(order._parts_core_vals(product, quantity, shop), order_id=order.id, parts_core_line_id=line.id, sequence=11 + sequence * 2))

    @api.model
    def quote(self, cart, shop_id=None):
        """The amounts of the cart as Odoo works them out for the order: the order is made and undone, so nothing is saved."""
        shop = self._shop(shop_id)
        lines = self._clean_lines(cart, shop)
        quiet = self.with_context(tracking_disable=True, mail_create_nosubscribe=True, mail_create_nolog=True)
        result = {}
        try:
            with self.env.cr.savepoint():
                # With a name of its own the order takes no number from the sequence.
                order = quiet.env["sale.order"].with_company(shop.company_id).create(dict(self._order_vals(cart, shop), name="-"))
                quiet._fill_order(order, lines, shop)
                deposits = order.order_line.filtered("parts_core_line_id")
                result.update({
                    "lines": [{"product_id": l.product_id.id, "price": l.price_unit, "discount": l.discount, "amount": l.price_subtotal}
                              for l in order.order_line - deposits],
                    "untaxed": order.amount_untaxed, "tax": order.amount_tax, "total": order.amount_total,
                    "cores": sum(deposits.mapped("price_subtotal")),
                })
                raise UndoOrder
        except UndoOrder:
            pass
        result["short"] = self._short(lines, shop)
        return result

    @api.model
    def _short(self, lines, shop):
        """Parts the system has too few of."""
        wanted = {}
        for product, quantity, _discount in lines:
            wanted[product] = wanted.get(product, 0) + quantity
        short = []
        for product, quantity in wanted.items():
            free = in_warehouse(product.with_company(shop.company_id), shop.warehouse_id).free_qty
            if is_stocked(product) and compare_qty(self.env, quantity, free) > 0:
                short.append({"product_id": product.id, "name": product.display_name, "free": max(0, free), "wanted": quantity})
        return short

    @api.model
    def _summary(self, order):
        order = order.sudo()
        invoices = order.invoice_ids.filtered(lambda m: m.move_type == "out_invoice")
        currency = order.currency_id
        return {
            "id": order.id, "name": order.name, "customer": order.partner_id.display_name, "quotation": order.state in ("draft", "sent"),
            "total": order.amount_total, "invoice_id": invoices[:1].id, "invoice": invoices[:1].name or "",
            "to_pay": sum(invoices.filtered(lambda m: m.payment_state != "in_payment").mapped("amount_residual")), "waiting": any(p.state not in ("done", "cancel") for p in order.picking_ids),
            "cores": sum(order.parts_core_ids.mapped("open_qty")), "core_day": str(order.parts_core_ids[:1].last_day or ""),
            "currency": {"symbol": currency.symbol, "after": currency.position == "after", "digits": currency.decimal_places},
        }

    @api.model
    def _fingerprint(self, cart, mode):
        """Tells a list that is sent twice from one that was changed in between."""
        lines = [(int(l["product_id"]), float(l.get("quantity") or 0), float(l.get("discount") or 0)) for l in cart.get("lines") or []]
        return hashlib.sha256(repr((mode, int(cart.get("partner_id") or 0), int(cart.get("journal_id") or 0), bool(cart.get("everything")), lines)).encode()).hexdigest()

    @api.model
    def save(self, cart, mode, shop_id=None):
        """``quote`` saves a quotation. ``sell`` confirms, delivers, invoices and, with a journal, takes the money."""
        if mode not in ("quote", "sell"):
            raise UserError(self.env._("Choose quotation or sale."))
        shop = self._shop(shop_id)
        token = str(cart.get("token") or "")[:64]
        if token:
            known = self.env["sale.order"].search([("parts_token", "=", token)], limit=1)
            if known:
                if known.parts_cart != self._fingerprint(cart, mode):
                    raise UserError(self.env._("This list was already saved as %s, before the last change. Open that order, or clear the list and start again.", known.name))
                return self._summary(known)
        lines = self._clean_lines(cart, shop)
        journal = shop._pay_journal(cart.get("journal_id")) if mode == "sell" else None
        order = self.env["sale.order"].with_company(shop.company_id).create(dict(self._order_vals(cart, shop), parts_token=token or False, parts_cart=self._fingerprint(cart, mode)))
        self._fill_order(order, lines, shop)
        if mode == "sell":
            order.action_confirm()
            order._parts_hand_over(everything=bool(cart.get("everything")))
            invoices = order._parts_invoice()
            if journal:
                order._parts_pay(invoices, journal)
        return self._summary(order)

    # ------------------------------------------------------------------ lost sales
    @api.model
    def log_lost(self, vals, shop_id=None):
        shop = self._shop(shop_id)
        vehicle = self._vehicle(vals.get("vehicle"))
        product = self.env["product.product"].search([("id", "=", int(vals.get("product_id") or 0))])
        partner = self.env["res.partner"].browse(int(vals.get("partner_id") or 0)).exists()
        price = 0.0
        if product:
            who = partner or shop.walkin_partner_id
            price = self._pricelist(who, shop)._get_products_price(product.with_company(shop.company_id), 1.0, currency=shop.company_id.currency_id)[product.id]
        lost = self.env["parts.lost"].create({
            "shop_id": shop.id, "product_id": product.id, "asked": (vals.get("asked") or "").strip()[:200] or product.default_code or product.name,
            "quantity": float(vals.get("quantity") or 1), "reason_id": int(vals.get("reason_id") or 0), "price": max(0.0, price),
            "partner_id": partner.id if partner and partner != shop.walkin_partner_id else False,
            "make_id": vehicle.get("make_id") or False, "model_id": vehicle.get("model_id") or False, "vehicle": self._vehicle_name(vehicle) or False,
            "note": (vals.get("note") or "").strip()[:300] or False,
        })
        return lost.id

    @api.model
    def print_invoice(self, order_id):
        """The invoice as PDF, for the seller who may read the order."""
        self.env["parts.shop"]._need_seller()
        order = self.env["sale.order"].search([("id", "=", int(order_id))])
        invoices = order.invoice_ids.filtered(lambda m: m.move_type == "out_invoice" and m.state == "posted")
        if not invoices:
            raise UserError(self.env._("There is no invoice to print yet."))
        return self.env.ref("account.account_invoices").report_action(invoices)
