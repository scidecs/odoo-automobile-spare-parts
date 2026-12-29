# -*- coding: utf-8 -*-
{
    "name": "Auto Spare Parts",
    "summary": "Find parts by any number or vehicle, sell, and lose no request",
    "description": """
Auto Spare Parts
================
One counter search by part number, old number, name or vehicle, with stock, shelf, price and alternatives. Counter sales and
quotations, core deposits, returns and warranty claims, lost sales, a reorder list and a checked spreadsheet import. Free, for Odoo 17, 18, 19 and 20, Community and Enterprise.
""",
    "version": "19.0.1.0.0",
    "category": "Sales",
    "author": "Scidecs",
    "maintainer": "Scidecs",
    "website": "https://www.scidecs.com/contact?source=odoo-store-automobile-spare-parts",
    "support": "hello@scidecs.com",
    "license": "LGPL-3",
    "depends": ["base", "web", "mail", "product", "sale_stock", "account"],
    "data": [
        "security/groups.xml",
        "security/ir.model.access.csv",
        "security/ir_rule_data.xml",
        "data/parts_data.xml",
        "report/parts_reports.xml",
        "views/parts_vehicle_views.xml",
        "views/parts_product_views.xml",
        "views/parts_lost_views.xml",
        "views/parts_return_views.xml",
        "views/parts_reorder_views.xml",
        "views/parts_import_views.xml",
        "views/parts_shop_views.xml",
        "views/sale_order_views.xml",
        "views/menus.xml",
        "data/scidecs_usage_data.xml",
    ],
    "assets": {
        "web.assets_backend": [
            "scidecs_spare_parts/static/src/counter/counter.scss",
            "scidecs_spare_parts/static/src/counter/counter.js",
            "scidecs_spare_parts/static/src/counter/counter.xml",
            "scidecs_spare_parts/static/src/year_field.js",
        ],
    },
    "external_dependencies": {"python": ["openpyxl"]},
    "images": ["static/description/cover.png"],
    "application": True,
    "installable": True,
    "auto_install": False,
}
