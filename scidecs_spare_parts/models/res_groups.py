# -*- coding: utf-8 -*-
from odoo import api, models


class ResGroups(models.Model):
    _inherit = "res.groups"

    @api.model
    def _parts_setup_groups(self):
        """Show the two roles as one drop-down on the user form: by category up to Odoo 18, by privilege from 19."""
        seller = self.env.ref("scidecs_spare_parts.group_parts_seller")
        manager = self.env.ref("scidecs_spare_parts.group_parts_manager")
        # From Odoo 18 on, products are changed by a role of their own.
        products = self.env.ref("product.group_product_manager", raise_if_not_found=False)
        if products:
            manager.write({"implied_ids": [(4, products.id)]})
        category = self.env.ref("scidecs_spare_parts.module_category_parts")
        if "privilege_id" not in self._fields:
            (seller | manager).write({"category_id": category.id})
            return
        privilege = self.env.ref("scidecs_spare_parts.privilege_parts", raise_if_not_found=False)
        if not privilege:
            privilege = self.env["res.groups.privilege"].create({"name": "Spare Parts", "category_id": category.id})
            self.env["ir.model.data"].create({
                "module": "scidecs_spare_parts", "name": "privilege_parts", "model": "res.groups.privilege",
                "res_id": privilege.id, "noupdate": True})
        (seller | manager).write({"privilege_id": privilege.id})
