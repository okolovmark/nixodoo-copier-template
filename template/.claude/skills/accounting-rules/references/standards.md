# The standards, where Odoo work meets them

Summaries in our own words, not the text of the standards. The names in the "In Odoo" parts
differ between versions (stock valuation above all): find the model or setting in the source of
the version you are on before you rely on it.

## IAS 2: inventories

- **Cost** is everything spent to bring the goods to their present place and condition: the
  purchase price, import duties, taxes the company cannot recover, inbound transport and
  handling, less trade discounts and rebates. For goods the company makes: also direct labour
  and a systematic share of production overheads (paragraphs 10-14).
- **Not in the cost**, expensed when they occur: abnormal waste, storage (unless a production
  step needs it), administrative overheads that do not serve production, selling costs
  (paragraph 16).
- **Method**: first-in first-out or weighted average for interchangeable items, the item's own
  cost for the others (paragraphs 23-25). Last-in first-out is not one of them.
- **Value**: the lower of cost and net realisable value (what a sale would bring, less the
  costs to finish and sell). A write-down is an expense of its period, and it is reversed when
  the value comes back (paragraphs 9, 33, 34).

In Odoo:

- Freight on a vendor bill stays out of the product cost unless a **landed cost**
  (`stock_landed_costs`) carries it to the receipts. A forwarder's own bill can be split over
  several receipts, by value, quantity, weight or volume.
- A landed cost raises the value of what is still in stock. The share of the units that
  already left goes to expense.
- A landed cost does not change the purchase order. A check that compares bills with orders
  still sees the difference.
- A higher product cost moves everything computed from it: margins, prices based on cost,
  transfer prices between companies. List those before proposing the change.

Page: <https://www.ifrs.org/issued-standards/list-of-standards/ias-2-inventories/>

## IFRS 15: revenue

- Revenue is recognised when control of the goods or service passes to the customer. Neither the
  invoice nor the payment decides it.
- Five steps: the contract, what was promised in it, the price, the price split over the
  promises, revenue as each promise is met.
- Money received before the transfer is a liability (a contract liability), not revenue.
- Expected returns, rebates and penalties lower the revenue when it is recognised, not when the
  credit note is written.

In Odoo:

- An invoice posts revenue on its accounting date. An invoicing policy on ordered quantities
  can post it before the delivery; one on delivered quantities follows the delivery only if the
  invoice is made in the same period.
- Look at the account a down payment invoice posts to: an income account books revenue too
  early.
- Shipping terms (Incoterms) can move the transfer to another day than the delivery order's.

Page: <https://www.ifrs.org/issued-standards/list-of-standards/ifrs-15-revenue-from-contracts-with-customers/>

## IAS 21: foreign currency

- A transaction is recorded at the rate of its own date (paragraph 21). An average rate for a
  period is acceptable while rates do not move much (paragraph 22).
- At period end, **monetary** items (cash, receivables, payables) are translated again at the
  closing rate, and the difference goes to profit or loss. **Non-monetary** items at historical
  cost (stock, equipment) keep the rate of their date (paragraphs 23, 28).
- An advance paid or received fixes the rate for the part of the purchase or sale it covers: the
  rate of the day of the advance (IFRIC 22).

In Odoo:

- Check which date a document takes its rate from: the invoice date, the accounting date or the
  receipt date. They differ on a late or backdated document, and the gap lands in an exchange
  difference or in the stock value.
- A missing rate falls back to an older one with no error. Check the rate's own date.
- Translation at period end is a separate step. Ask who runs it before you rely on an open
  balance in company currency.

Page: <https://www.ifrs.org/issued-standards/list-of-standards/ias-21-the-effects-of-changes-in-foreign-exchange-rates/>

## IAS 16: equipment

- An asset is something used for more than one period, with benefits that are probable and a cost
  that can be measured. Its cost includes the purchase price, duties, and what it takes to put it
  in place and make it work, delivery and installation included (paragraphs 7, 16, 17).
- Not in its cost: staff training, administration, opening a new site (paragraph 19).
- Depreciation starts when the asset is available for use, not when it is first used or paid
  (paragraph 55).
- Day-to-day servicing is an expense. A replaced part can be an asset of its own (paragraphs 12, 13).

In Odoo:

- What decides is the account on the bill line, usually from the product's category. A product
  bought as a service or consumable never enters stock valuation.
- The amount below which equipment is expensed is the company's policy. Ask for it and write it
  down.
- Depreciation needs an asset module. Odoo Community has none of its own.

Page: <https://www.ifrs.org/issued-standards/list-of-standards/ias-16-property-plant-and-equipment/>

## IAS 8: errors and changed estimates

- **An error of a past period** (a wrong amount, a fact missed), when it is material: the past
  figures are restated. When it is not: corrected in the current period.
- **A changed estimate** (a new useful life, a new allowance): from now on, past figures stay.
- **A changed policy** (freight moves from expense into cost): applied to the past as well, as far
  as that is practicable. This is why the start date of such a change is the accountant's
  decision, not a developer's default.
- Whether something is material is the accountant's judgement.

In Odoo:

- A data fix never moves a posted entry of a closed period. It takes a new entry in an open one,
  or the accountant opens the period.
- Before a script touches a posted document: its accounting date, the lock dates, whether it is
  reconciled or in a filed report.
- Changing a setting (cost method, valuation, a category's accounts) can post entries of its own.
  Try it on a copy and read every entry it makes.

The standard is titled "Basis of Preparation of Financial Statements" from the day IFRS 18
applies, for years that start on or after 1 January 2027.

Page: <https://www.ifrs.org/issued-standards/list-of-standards/ias-8-accounting-policies-changes-in-accounting-estimates-and-errors/>

## Cut-off: received and not billed, billed and not received

- A cost belongs to the period in which the goods or services were received, whether or not the
  bill has come. What was received and not billed yet is an accrual, a liability (IAS 37,
  paragraph 11).
- A bill for goods that have not arrived is not a cost of the period either.

In Odoo:

- With automatic valuation, the interim (stock input and output) accounts hold the difference
  between receipts and bills. At period end their balance must be explained by open receipts and
  open bills. An amount nobody can explain is an error, not an accrual.
- Services and goods outside automatic valuation have no such account: they need an accrual entry
  made for the period and reversed after it.
- A bill priced differently from its receipt leaves a difference. Know where it posts before you
  change a price on a confirmed order.

Page: <https://www.ifrs.org/issued-standards/list-of-standards/ias-37-provisions-contingent-liabilities-and-contingent-assets/>
