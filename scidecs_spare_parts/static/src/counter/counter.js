/** @odoo-module **/
// Written for OWL 2 (Odoo 17 to 19) and OWL 3 (Odoo 20): plain hooks, no static props on OWL 3, "this." in templates.
import * as owl from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { _t } from "@web/core/l10n/translation";

const reactive = owl.proxy || owl.useState;
const KEEP = "scidecs_spare_parts.cart";
const NO_VEHICLE = { make_id: 0, model_id: 0, year: 0, engine_id: 0 };

export class PartsCounter extends owl.Component {
    static template = "scidecs_spare_parts.Counter";

    setup() {
        if (owl.useProps) {
            this.props = owl.useProps(); // Owl 3 (Odoo 20)
        }
        this.orm = useService("orm");
        this.actionService = useService("action");
        this.notification = useService("notification");
        this.state = reactive({
            data: null, text: "", vehicle: { ...NO_VEHICLE }, models: [], category: 0, found: null, searching: false,
            customer: null, people: null, who: "", adding: false, name: "", phone: "",
            lines: [], amounts: null, everything: false, journal: 0, busy: false, token: "",
            lost: null, done: null,
        });
        this.asked = 0;
        this.counted = 0;
        owl.onWillStart(() => this.start());
        owl.onMounted(() => this.focus());
        owl.onWillUnmount(() => {
            clearTimeout(this.wait);
            clearTimeout(this.pricing);
        });
    }

    call(method, args) {
        return this.orm.call("parts.counter", method, args || []);
    }

    focus() {
        const box = document.querySelector(".o_parts_counter .o_parts_search");
        if (box) {
            box.focus();
            box.select();
        }
    }

    // ---------------------------------------------------------------- start
    async start(shop) {
        const data = await this.call("get_data", [shop || false]);
        this.state.data = data;
        if (!data.shops.length) {
            return;
        }
        this.state.customer = data.customer;
        this.state.token = this.newToken();
        const kept = this.kept();
        if (kept && kept.shop_id === data.shop_id) {
            Object.assign(this.state, { customer: kept.customer, lines: kept.lines, vehicle: kept.vehicle, text: kept.text, token: kept.token });
            if (kept.vehicle.make_id) {
                this.state.models = await this.call("get_models", [kept.vehicle.make_id]);
            }
            if (kept.lines.length) {
                this.price();
            }
            if (kept.text || kept.vehicle.model_id) {
                await this.search();
            }
        }
    }

    // The list survives opening a part or an order and coming back, in this browser tab only.
    kept() {
        try {
            return JSON.parse(window.sessionStorage.getItem(KEEP) || "null");
        } catch {
            return null;
        }
    }

    keep() {
        const s = this.state;
        try {
            window.sessionStorage.setItem(KEEP, JSON.stringify({
                shop_id: s.data.shop_id, customer: s.customer, lines: s.lines, vehicle: s.vehicle, text: s.text, token: s.token }));
        } catch {
            // Private windows may refuse storage; the counter works without it.
        }
    }

    newToken() {
        const bytes = new Uint8Array(16);
        window.crypto.getRandomValues(bytes);
        return Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
    }

    async pickShop(ev) {
        const shop = parseInt(ev.target.value);
        clearTimeout(this.pricing);
        this.counted++;
        Object.assign(this.state, { lines: [], amounts: null, everything: false, journal: 0, found: null, done: null, text: "", category: 0, vehicle: { ...NO_VEHICLE }, models: [] });
        window.sessionStorage.removeItem(KEEP);
        await this.start(shop);
    }

    // ---------------------------------------------------------------- search
    type(ev) {
        this.state.text = ev.target.value;
        this.state.category = 0;
        clearTimeout(this.wait);
        this.wait = setTimeout(() => this.search(), 250);
    }

    key(ev) {
        if (ev.key === "Enter") {
            clearTimeout(this.wait);
            this.state.text = ev.target.value;
            this.search(true);
        }
    }

    async search(enter) {
        const s = this.state;
        const turn = ++this.asked;
        s.lost = null;
        if (s.text.trim().length < 2 && !s.vehicle.model_id) {
            s.found = null;
            s.searching = false;
            this.keep();
            return;
        }
        s.searching = true;
        try {
            const found = await this.call("find_parts", [s.text, { ...s.vehicle }, s.category || false, s.customer.id, s.data.shop_id]);
            if (turn !== this.asked) {
                return; // a newer search is on its way
            }
            s.found = found;
        } finally {
            if (turn === this.asked) {
                s.searching = false;
            }
        }
        this.keep();
        // A scanned barcode or a full number with one answer goes straight on the list.
        if (enter && s.found.items.length === 1 && s.found.items[0].free > 0 && !s.found.beyond && s.found.items[0].fit !== "no") {
            this.add(s.found.items[0]);
            this.focus();
        }
    }

    async setVehicle(field, ev) {
        const value = parseInt(ev.target.value) || 0;
        const v = this.state.vehicle;
        if (field === "make_id") {
            Object.assign(v, NO_VEHICLE, { make_id: value });
            this.state.models = value ? await this.call("get_models", [value]) : [];
        } else if (field === "model_id") {
            Object.assign(v, { model_id: value, year: 0, engine_id: 0 });
        } else {
            v[field] = value;
        }
        this.state.category = 0;
        await this.search();
    }

    async clearVehicle() {
        Object.assign(this.state.vehicle, NO_VEHICLE);
        this.state.models = [];
        this.state.category = 0;
        await this.search();
    }

    model() {
        return this.state.models.find((m) => m.id === this.state.vehicle.model_id);
    }

    engines() {
        const model = this.model();
        return model ? model.engines : [];
    }

    years() {
        const model = this.model();
        const now = new Date().getFullYear() + 1;
        const last = (model && model.year_to) || now;
        const first = (model && model.year_from) || last - 40;
        const years = [];
        for (let year = last; year >= first; year--) {
            years.push(year);
        }
        return years;
    }

    async pickCategory(id) {
        this.state.category = this.state.category === id ? 0 : id;
        await this.search();
    }

    clearText() {
        this.state.text = "";
        this.state.category = 0;
        this.search();
        this.focus();
    }

    // ---------------------------------------------------------------- texts
    money(value) {
        const c = this.state.done ? this.state.done.currency : this.state.customer.currency;
        const text = (value || 0).toLocaleString(undefined, { minimumFractionDigits: c.digits, maximumFractionDigits: c.digits });
        return c.after ? `${text} ${c.symbol}` : `${c.symbol} ${text}`;
    }

    count(value) {
        return (value || 0).toLocaleString(undefined, { maximumFractionDigits: 2 });
    }

    stockText(item) {
        if (!item.stocked) {
            return _t("Not counted");
        }
        return item.free > 0 ? _t("%s in stock").replace("%s", this.count(item.free)) : _t("Not in stock");
    }

    matchText(item) {
        const m = item.matched;
        const words = { replaced: _t("Replaces old number"), original: _t("Original number"), alternative: _t("Same as") }[m.kind];
        return [words, m.brand, m.name].filter(Boolean).join(" ");
    }

    // ---------------------------------------------------------------- the list
    add(item) {
        const line = this.state.lines.find((l) => l.product_id === item.id);
        if (line) {
            line.quantity += 1;
        } else {
            this.state.lines.push({
                product_id: item.id, code: item.code, name: item.name, brand: item.brand, shelf: item.shelf, core: item.core, tracked: item.tracked, quantity: 1, discount: 0 });
        }
        this.state.done = null;
        this.price();
    }

    step(line, by) {
        line.quantity = Math.max(1, (line.quantity || 0) + by);
        this.price();
    }

    setLine(line, field, ev) {
        const value = parseFloat(String(ev.target.value).replace(",", "."));
        line[field] = isNaN(value) || value < 0 ? (field === "quantity" ? 1 : 0) : value;
        if (field === "quantity" && !line.quantity) {
            line.quantity = 1;
        }
        if (field === "discount" && line.discount > this.state.data.max_discount) {
            line.discount = this.state.data.max_discount;
            this.notification.add(_t("Your limit is %s percent.").replace("%s", this.state.data.max_discount), { type: "warning" });
        }
        this.price();
    }

    remove(line) {
        this.state.lines.splice(this.state.lines.indexOf(line), 1);
        this.price();
    }

    cart() {
        const s = this.state;
        return {
            partner_id: s.customer.id, vehicle: { ...s.vehicle }, token: s.token, journal_id: s.journal || false, everything: s.everything,
            lines: s.lines.map((l) => ({ product_id: l.product_id, quantity: l.quantity, discount: l.discount })) };
    }

    price() {
        this.keep();
        clearTimeout(this.pricing);
        const turn = ++this.counted;
        if (!this.state.lines.length) {
            Object.assign(this.state, { amounts: null, everything: false });
            return;
        }
        this.pricing = setTimeout(async () => {
            let amounts;
            try {
                amounts = await this.call("quote", [this.cart(), this.state.data.shop_id]);
            } catch (error) {
                if (turn === this.counted) {
                    this.state.amounts = null; // no old total beside a changed list
                }
                throw error;
            }
            if (turn === this.counted) {
                this.state.amounts = amounts;
                if (!amounts.short.length) {
                    this.state.everything = false;
                }
            }
        }, 200);
    }

    amount(index) {
        const a = this.state.amounts;
        return a && a.lines[index] && a.lines[index].product_id === this.state.lines[index].product_id ? a.lines[index] : null;
    }

    short(line) {
        return this.state.amounts && this.state.amounts.short.find((p) => p.product_id === line.product_id);
    }

    clearCart() {
        clearTimeout(this.pricing);
        this.counted++;
        Object.assign(this.state, { lines: [], amounts: null, everything: false, journal: 0, customer: this.state.data.customer, people: null, who: "", token: this.newToken() });
        this.keep();
    }

    showList() {
        document.querySelector(".o_parts_counter .o_parts_right").scrollIntoView({ behavior: "smooth" });
    }

    set(field, value) {
        this.state[field] = value;
    }

    // ---------------------------------------------------------------- customer
    openPeople() {
        Object.assign(this.state, { people: [], who: "", adding: false });
    }

    typeWho(ev) {
        this.state.who = ev.target.value;
        clearTimeout(this.waitWho);
        this.waitWho = setTimeout(async () => {
            const text = this.state.who;
            const people = await this.call("find_customers", [text, this.state.data.shop_id]);
            if (text === this.state.who && this.state.people) {
                this.state.people = people;
            }
        }, 250);
    }

    async pickCustomer(customer) {
        Object.assign(this.state, { customer, people: null, adding: false });
        this.price();
        await this.search();
    }

    startAdding() {
        const number = /^[+\d\s()-]+$/.test(this.state.who.trim());
        Object.assign(this.state, { adding: true, name: number ? "" : this.state.who, phone: number ? this.state.who : "" });
    }

    async saveCustomer() {
        if (!this.state.name.trim()) {
            this.notification.add(_t("Type the name of the customer."), { type: "warning" });
            return;
        }
        await this.pickCustomer(await this.call("add_customer", [this.state.name, this.state.phone, this.state.data.shop_id]));
    }

    // ---------------------------------------------------------------- saving
    async save(mode) {
        const s = this.state;
        if (s.busy || !s.lines.length) {
            return;
        }
        s.busy = true;
        try {
            clearTimeout(this.pricing);
            const done = await this.call("save", [this.cart(), mode, s.data.shop_id]);
            s.done = done;
            this.clearCart();
            Object.assign(s, { found: null, text: "", vehicle: { ...NO_VEHICLE }, models: [], category: 0 });
            this.keep();
        } finally {
            s.busy = false;
        }
    }

    next() {
        this.state.done = null;
        this.start(this.state.data.shop_id);
        setTimeout(() => this.focus(), 50);
    }

    async printInvoice() {
        return this.actionService.doAction(await this.call("print_invoice", [this.state.done.id]));
    }

    openForm(model, id) {
        return this.actionService.doAction({ type: "ir.actions.act_window", res_model: model, res_id: id, views: [[false, "form"]], target: "current" });
    }

    openAction(name) {
        return this.actionService.doAction("scidecs_spare_parts." + name);
    }

    // ---------------------------------------------------------------- lost sales
    askLost(item) {
        this.state.lost = {
            product_id: item ? item.id : 0, title: item ? `${item.code} ${item.name}`.trim() : this.state.text.trim(), asked: this.state.text.trim(),
            quantity: 1, note: "" };
    }

    setLost(field, ev) {
        this.state.lost[field] = field === "quantity" ? parseFloat(ev.target.value) || 1 : ev.target.value;
    }

    async saveLost(reason) {
        const l = this.state.lost;
        if (this.state.busy) {
            return;
        }
        if (!l.product_id && !l.asked.trim()) {
            this.notification.add(_t("Type what the customer asked for."), { type: "warning" });
            return;
        }
        this.state.busy = true;
        try {
            await this.call("log_lost", [{
                product_id: l.product_id, asked: l.asked, quantity: l.quantity, note: l.note, reason_id: reason.id, partner_id: this.state.customer.id,
                vehicle: { ...this.state.vehicle } }, this.state.data.shop_id]);
            this.state.lost = null;
            this.notification.add(_t("Lost sale noted."), { type: "success" });
        } finally {
            this.state.busy = false;
        }
    }
}

if (!owl.useProps) {
    PartsCounter.props = ["*"];
}

registry.category("actions").add("scidecs_spare_parts.counter", PartsCounter);
