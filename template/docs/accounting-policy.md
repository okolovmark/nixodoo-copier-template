# Accounting policy

What the company's accountant decided about amounts that Odoo work can move between accounts,
periods or product costs. This file belongs to the project: the template writes it once and never
overwrites it.

- **Read it before a change or a data fix** that touches stock valuation, product cost, a bill, an
  invoice, an exchange rate, a fixed asset or a closed period. A decision written here is not
  raised again unless the facts changed.
- **No row for it: ask the accountant**, also when the request itself names the account. Give one
  real document with its amounts and accounts, how many there were and for how much in the last 12
  months, and what each answer would change. Say what the accounting standard expects, and leave the
  choice to them.
- **Only a decision goes under "Decided"**, with the name and the date. What the system does today and
  nobody confirmed goes under "Seen, not confirmed".

## Reporting framework

| Company | Framework (IFRS, US GAAP, local) | Confirmed by, date |
|---|---|---|

## Decided

| Topic | Policy | Decided by, date | Where it is written |
|---|---|---|---|

Topics worth a row: inbound freight and duty (cost or expense, and from which amount), cost method
per product category, the amount from which equipment is an asset, which date gives the exchange
rate, down payments, who closes a period and who may correct a closed one.

## Seen, not confirmed

| Topic | What the system does today | Example | Question open with |
|---|---|---|---|
