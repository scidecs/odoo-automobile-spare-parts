# -*- coding: utf-8 -*-
"""Small shims so one code base installs on Odoo 17, 18, 19 and 20."""
from odoo import _
from odoo import models, release
from odoo.exceptions import AccessError
from odoo.tools import float_compare

ODOO_MAJOR = int(str(release.version_info[0]).split("~")[-1].split(".")[0])

# Odoo 19+ ignores ``_sql_constraints``; ``models.Constraint`` does not exist on
# Odoo 18. Both forms yield the same PostgreSQL constraint name.
HAS_CONSTRAINT = hasattr(models, "Constraint")

# ``type='json'`` is a deprecated alias of ``jsonrpc`` since Odoo 19.
JSON_ROUTE = "jsonrpc" if ODOO_MAJOR >= 19 else "json"


def sql_constraints(namespace, *specs):
    """Declare ``(key, definition, message)`` constraints in a model body."""
    if HAS_CONSTRAINT:
        for key, definition, message in specs:
            namespace["_%s" % key] = models.Constraint(definition, message)
    else:
        namespace["_sql_constraints"] = [tuple(spec) for spec in specs]


def has_field(env, model, field):
    return field in env[model]._fields


# The groups given to a user directly.
OWN_GROUPS_FIELD = "group_ids" if ODOO_MAJOR >= 19 else "groups_id"

# List views were called "tree" up to Odoo 17.
LIST_VIEW = "list" if ODOO_MAJOR >= 18 else "tree"

# The decimal precision of quantities was renamed in Odoo 19.
QTY_DIGITS = "Product Unit" if ODOO_MAJOR >= 19 else "Product Unit of Measure"


def refuse_values(records, vals, protected=()):
    """Odoo lets anyone with write access store a value in a field that is normally worked out, such as a total.
    Refuse those, and the ones only the app's own steps may set."""
    for name in vals:
        field = records._fields.get(name)
        if field and (name in protected or field.related or (field.compute and field.readonly)):
            raise AccessError(_("%s can't be typed in. The app fills it in.", field._description_string(records.env)))


def without_defaults(records, names):
    """``default_...`` keys in the context of a call are values too: drop those for ``names`` and for worked out fields."""
    def allowed(key):
        field = records._fields.get(key[8:]) if key.startswith("default_") else None
        return not field or not (key[8:] in names or field.related or (field.compute and field.readonly))
    return records.with_context({key: value for key, value in records.env.context.items() if allowed(key)}) if any(
        not allowed(key) for key in records.env.context) else records


def field_named(env, model, *names):
    """The first of ``names`` that exists: Odoo renamed several fields between 17 and 20."""
    return next(name for name in names if name in env[model]._fields)


def move_uom_field(env):
    """``product_uom`` on stock.move was renamed ``uom_id`` in Odoo 20."""
    return field_named(env, "stock.move", "product_uom", "uom_id")


# Years and the like are not added up in groups; the name of the setting changed in Odoo 18.
NO_SUM = {"aggregator": False} if ODOO_MAJOR >= 18 else {"group_operator": False}


def compare_qty(env, first, second):
    """-1, 0 or 1. Units have no rounding of their own since Odoo 20, so quantities are compared with the decimals set for them."""
    return float_compare(first, second, precision_digits=env["decimal.precision"].precision_get(QTY_DIGITS))


def is_stocked(product):
    return product.is_storable if "is_storable" in product._fields else product.type == "product"


def storable_values(env):
    """Values of a stocked product; up to Odoo 17 it was a product type of its own."""
    return {"type": "consu", "is_storable": True} if has_field(env, "product.template", "is_storable") else {"detailed_type": "product"}


def is_tracked(product):
    return product.tracking in ("lot", "serial")


def in_warehouse(products, warehouse):
    """Stock figures of one warehouse; the context key was renamed after Odoo 17."""
    return products.with_context(warehouse=warehouse.id, warehouse_id=warehouse.id)


def line_uom(line):
    """The unit of a sales order line; the field was renamed in Odoo 19."""
    return line["product_uom_id" if "product_uom_id" in line._fields else "product_uom"]


def invoice_policy(line):
    return line.invoice_policy if "invoice_policy" in line._fields else line.product_id.invoice_policy


def check_access(records, operation):
    """Raise ``AccessError`` when the user may not do ``operation`` on ``records``."""
    if ODOO_MAJOR >= 18:
        records.check_access(operation)
    else:
        records.check_access_rights(operation)
        records.check_access_rule(operation)
