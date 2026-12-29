/** @odoo-module **/
// A year: 2015, not 2,015, and nothing instead of 0.
import { registry } from "@web/core/registry";
import { IntegerField, integerField } from "@web/views/fields/integer/integer_field";

export class PartsYearField extends IntegerField {
    get formattedValue() {
        const year = this.props.record.data[this.props.name];
        return year ? String(year) : "";
    }
}

registry.category("fields").add("parts_year", { ...integerField, component: PartsYearField });
