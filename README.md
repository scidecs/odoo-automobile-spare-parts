# Auto Spare Parts

A parts counter inside Odoo: find a part by any number, name or vehicle, see stock, shelf, price and alternatives, sell it, and
write down what you could not sell. Free, LGPL-3, for Odoo 17, 18, 19 and 20, Community and Enterprise.
Published by [Scidecs](https://www.scidecs.com).

## Install

Copy `scidecs_spare_parts` into your addons folder, restart Odoo, update the apps list and install **Auto Spare Parts**.
Sales, Inventory and Invoicing are installed with it. Set up a chart of accounts before the first sale.
Everyone with Odoo's *Settings* rights gets the role *Spare Parts Manager*, and with it the manager roles of Sales and Inventory. Give roles
to others in their user form.

## Set up

1. **Settings > Shops.** One shop for each warehouse with a counter: payment
   buttons, seller discount limit, days for returns and old
   parts. The first shop is made when the counter opens. Check the taxes and the account of the deposit product. For cash sales Odoo needs a journal of the type Cash.
2. **Parts > Import a Spreadsheet.** Download the empty spreadsheet, fill it in, check it, then import. Or add parts by hand.
3. **Customer price levels** are Odoo price lists. The shop form says when they are off, and an administrator can switch them on there.
4. **Counter.** Type a number.

The app comes without vehicle or part data. You enter or import your own.

## How it works

- **Search.** Dashes, dots, spaces and capitals don't matter. It looks in your part number, original numbers, numbers of other brands,
  replaced numbers, barcode, name, brand and category. Choose make, model, year and engine to see what fits.
- **Alternatives.** Parts that share a number of four or more characters are offered for each other. *Replaced By* names the part to
  sell instead of an old one.
- **Sell.** Makes and confirms an Odoo sales order, delivers what is in stock, posts the invoice and records the payment.
- **Quotation.** Saves the list as an Odoo quotation.
- **Lost sale.** One button on every part and after every search: what was asked for, how many, why, and for which vehicle.
- **Reorder list.** Parts below their minimum, plus what customers asked for and did not get. With Odoo Purchase it makes draft
  purchase orders; without it you print or export the list.
- **Core deposits.** Charged with the part on its own line. When the old part comes in, a credit note gives the deposit back.
- **Returns and warranty.** The part goes back in stock or to a separate location, and the customer gets a credit note or the same
  part again. You can note what the supplier says about the claim.

## Rules worth knowing

| Subject | Rule |
|---|---|
| Vehicles | An empty model, engine or year on a part means all of them |
| Nothing listed for the vehicle | Parts that match the text are still shown, marked as not listed |
| Too few in stock | What is there is delivered, the rest stays open on the order. *The customer takes everything now* delivers all of it and leaves the stock below zero |
| Invoice | What was delivered, for parts with the invoicing policy *Delivered quantities*. Imported parts get it. Parts set to *Ordered quantities*, Odoo's default for parts made by hand, are charged in full at once |
| Same sale sent twice | Saved once. If the list was changed in between, the app says so |
| Deposit | One for each piece that was delivered. It follows the quantity of the part |
| Last day for returns and old parts | Counted from the posted invoice |
| Return | Not more than was delivered, invoiced and not returned yet. The credit note uses the prices and taxes of the invoice |
| Late returns, warranty, credit without the part | A manager decides |
| Import | A part with a problem in any row is left out completely. Opening stock is used for new parts only |
| Lost sales | Reasons such as the price can be set not to count for reordering |

## Who can do what

| | Counter | Spare Parts Manager |
|---|---|---|
| Search, sell, quotations, lost sales | yes | yes |
| Discount at the counter | up to the limit of the shop | any |
| Take old parts back | until the last day | any time |
| Returns | in time and with the part | all |
| Warranty claims | write down | decide |
| Parts, vehicles, numbers, shelves, import | read | yes |
| Reorder list, purchase orders | no | yes (purchase orders need a Purchase role) |
| Settings | no | yes |

The role Counter includes *Odoo Sales, all documents*. So the discount limit holds on the counter screen, not on a quotation opened in Odoo Sales. A user without a role sees nothing of the counter.

## Limits to know about

- No vehicle or part catalogue, no number plate or VIN lookup and no connection to online catalogues.
- No web shop, and no connection to card machines. The payment buttons record what you took.
- Parts with lot or serial numbers can be sold, but their delivery and return are finished in Odoo Inventory.
- Warehouses that pick or pack in separate steps finish the delivery in Odoo Inventory.
- One currency per sale, from the customer's price list.
- The spreadsheet can have 20,000 rows and 15 MB. Split larger files.
- CSV files always work. Excel files (.xlsx) work on Odoo 18, 19 and 20, and on Odoo 17 with Python below 3.12. Odoo 17 on Python 3.12
  or later brings nothing that reads them: install the Python library `openpyxl` there, or save the file as CSV. The app says so.
- Not yet used in a real shop. Tried with invented data only. The screens were looked at by eye on Odoo 18, 19 and 20, not on 17.
- The automatic tests run on Odoo Community only.

## Development

`scripts/make_series.py <17|18|19|20> <dest>` writes the module for one Odoo version. The tests need no demo data. They run on GitHub on Odoo Community:
96 on each of 17, 18 and 19, and 98 on 20, with a sale in a real browser. Odoo 17 is tested on Python 3.11 and 3.12.

Search speed was measured on Odoo 19 with 100,000 invented parts, 200,000 other numbers and 300,000 vehicle lines, one user at a
time, on an Apple M4 Max with PostgreSQL 15: 260 searches by number, part of a number, name and vehicle took 40 ms in the middle and
104 ms at most, on the server without the network. Your server will differ.

## Usage reporting and update alerts

After an install or upgrade from Apps, an administrator is asked once for an email or phone number for update alerts and
set-up help. *Skip* sends no contact details and is not asked again.

The app checks once a day for updates and critical fixes and shows them in *Spare Parts > Updates & Alerts*. The daily
report contains an install ID, the Odoo address, company names and country, Odoo and app versions, user counts, record counts
for this app and an alert contact if you entered one. Never customers, parts, part numbers, vehicles, prices or amounts.
Turn it off on the same screen. Each administrator gets one to-do per new version, removed after the upgrade.
