# Mortgage Studio

A Python/Flask web app using the live rates behind ING's
[current mortgage rates page](https://www.ing.nl/particulier/hypotheek/actuele-hypotheekrente).
Both mortgages use linear repayment.

## Run locally

Python 3.10 or newer:

```sh
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python app.py
```

Open http://127.0.0.1:5000. The VS Code **Run Mortgage Studio** task starts the
same server after setup. No server-side browser installation is required.
The local server reloads Python changes and checks for updated templates.
Refresh the browser after edits to load the matching HTML and JavaScript.
If an older server is still running from before this reload setup, stop it with
Ctrl+C and start it again once.

## Run with Docker / Coolify

```sh
docker build -t mortgage-studio .
docker run -p 8000:8000 mortgage-studio
```

Open http://127.0.0.1:8000. The image runs Gunicorn as a non-root user with a
built-in health check on `/`. It uses one worker with 8 threads so the
15-minute ING rate cache is shared, and a 120 s timeout for slow ING responses.
Set `PORT` to listen on a different port.

In Coolify, push this folder to a Git repository, create a new resource from it,
choose the **Dockerfile** build pack, set the exposed port to **8000** and
assign a domain. No volumes, database or environment variables are required.
The server needs outbound HTTPS access to `api.www.ing.nl`. Saved form entries
stay in each visitor's browser, not on the server.

## Automatic inputs and results

Enter the current mortgage's original start date, fixed annual rate, outstanding
balance today and original total term (looptijd) at the top. The outstanding
balance is entered **once** and reused for all financing and payment calculations.
Enter the purchase price, new-house energy label, market value, expected selling
price, selling costs and savings contributed. Fees, the new mortgage term and
fixed-rate period are editable. New-loan terms and WOZ/tax settings are grouped
before the results. Edits, including cleared fields and custom fees, are saved in
this browser's local storage and restored on refresh. Results are recalculated,
not stored. Clear the site's browser data to remove saved entries.

There are no checkboxes or buttons. Changes clear outdated results immediately
and recalculate after 350 ms of inactivity. Inputs stay editable during requests;
responses for superseded values are ignored. Invalid/incomplete fields explain
what to enter; server failures show errors and the next edit retries.

The current mortgage is always included and carried over, capped at the
after-sale required mortgage balance, subject to lender approval. The new loan
amount is derived automatically from the **after-sale** financing scenario.
The total secured mortgage (carried-over + new) determines ING's LTV bracket;
only the new portion is charged today's ING rate. The active ING payment account
discount is always enabled. NHG eligibility is **not** assumed: the calculator
uses LTV rates; NHG rates in the explorer are reference only.

Separate panels show current and new payments. **Both mortgages together** adds
their monthly payments, interest and pay-off, and displays the total balance.
It waits for all required calculations rather than displaying incomplete totals.
Partial carry-over scales the old payment to the retained balance and is clearly
labelled as an estimate requiring lender confirmation. Zero new borrowing is
supported. Combined totals sum displayed amounts rounded to cents, so a one-cent
rounding difference between payment and interest plus pay-off is possible.
The chart and expandable monthly schedule apply to the new mortgage.

## Financing assumptions

Default editable fees from the supplied example: transfer deed EUR 800, advice
EUR 2,450, processing EUR 750, valuation EUR 635, bridging fee EUR 635 and mortgage
deed EUR 800. Transfer tax is 2% of the purchase price; exemptions are not assessed.
All fees remain included until edited, even if bridging is unnecessary.

- Total costs = purchase price + transfer tax + the six fees.
- Net sale equity = expected selling price - outstanding mortgage - selling costs.
- Negative equity is shown explicitly and added to funding needed.
- Estimated bridge limit = max(90% of selling price - mortgage - selling costs, 0).
  Bridge used is capped at funding needed after savings.
- Before sale: mortgage needed = max(funding needed - savings - bridge used, 0).
- After sale: mortgage needed = max(funding needed - savings - positive equity, 0).
  The bridge is repaid from sale proceeds, not deducted again as additional equity.
- Carried mortgage = min(outstanding balance, required mortgage); the remainder
  is new borrowing. Excess funds appear as surplus.

Both scenarios balance separately. Financing arithmetic uses decimals rounded
to cents. The bridge is an estimate, not an ING offer; borrowing and carry-over
are subject to lender approval. Overlapping old/new payments,
fees not entered, affordability, lender limits and tax deductibility / Box 1
status are not assessed.

## Bridging interest

Enter the bridging annual interest rate (default **5.02%**) and duration (default
**3 months**, editable from 1 to 120 whole months). Monthly interest is the
**bridging amount used**, not the maximum estimated limit, multiplied by the
annual percentage / 1200. The full balance is assumed outstanding throughout
the duration, interest-only, with no compounding or daily proration.

The overview displays monthly interest, total interest over the duration,
total bridging cost including the existing bridging fee, and total purchase
costs including bridging interest. The fee is already included in mortgage
costs and is not counted again in the overall purchase total. Interest totals
use unrounded monthly interest and round only at the end, so multiplying the
displayed monthly amount may differ by a cent.

Interest is treated as a separate cash expense, not added to mortgage funding
or the combined **after-sale** monthly payment. Zero interest or no bridge used
gives zero interest costs. The editable bridging fee remains included until
changed, even if no bridge is used. All amounts update automatically.

## Current mortgage assumptions

The original term starts on the original start date, not today. Calculations
use today's date in Europe/Amsterdam. Monthly repayments are assumed due on
anniversaries of the start date, beginning one month after it. Missing days are
clamped to month-end without shifting subsequent anniversaries. Payments due
through today are assumed already made.

Pay-off = today's balance / remaining repayment months.
Next monthly interest = today's balance × entered annual rate / 1200.
No daily-interest proration or arrears calculation. Future-start and matured
mortgages are rejected explicitly; zero interest is supported. Extra repayments
or lender rules may change the contractual payment. Current-mortgage and
financing results work independently of ING availability.

## Hypotheekrenteaftrek estimate

One remaining deduction-years input applies to **both mortgages**, measured
from now: 2 means 24 monthly deductions, then no mortgage-interest deduction
for either loan. WOZ value is entered separately from purchase price and market
value. The estimated effective forfait percentage is editable, defaulting to
the standard **0.35%**. This is not a complete statutory WOZ-band calculator:
low-value and expensive homes may require a different effective percentage.
Enter the applicable annual forfait / WOZ × 100 in that field.

The net results use **2026**, non-AOW **second-bracket 37.56%** assumptions:

- Interest relief = eligible combined monthly interest × 37.56%.
- Annual forfait = WOZ × entered forfait percentage / 100, applied once.
- Monthly net forfait tax = (annual forfait / 12 - estimated Hillen relief) × 37.56%.
- Hillen relief = max(monthly forfait - deductible monthly interest, 0) × 71.867%.
- Net payment = interest + pay-off - interest relief + net forfait tax.

The price comparison line chart plots the first after-sale net payment against
the basic purchase price (before costs), connecting estimates at 5% intervals
from 15% below to 35% above the entered price, within supported price limits.
Each estimate recalculates transfer tax, borrowing, carry-over, the applicable
ING rate and tax relief. Market value, WOZ and all other inputs stay fixed.
Both axes use a whole-euro grid. The dotted vertical line marks the entered
price 30% of the way across the plot; expand the table for exact amounts.

After deduction ends, interest relief is zero but forfait can still create a
tax charge under the assumed continued Box 1 treatment. Actual expiry and Box 3
classification may differ. Pay-off is never deductible. The panel shows net
payment, net interest, relief, forfait and a monthly net-payment projection
through the longer outstanding mortgage term. The milestone table shows each
calendar year switch, each applicable fixed-rate expiry, deduction expiry,
and the first mortgage payoff, together with the combined net payment after
the change. Coincident events are listed separately with the same payment.

The projection starts in the current calendar month in Amsterdam. Dates denote
the **first day of the month in which the change takes effect**, rather than
contractual payment or maturity dates. For example, 12 remaining payments
mean a payoff takes effect in the thirteenth projected month. Year-switch
payments are the January estimates; the tax rules and WOZ remain fixed, so
no annual tax adjustment is predicted. After the last payoff, the displayed
net amount can still include the assumed forfait tax.

Enter an estimated renewal rate for the new mortgage and, optionally, the
months remaining on the current mortgage's fixed rate and its renewal rate.
If a renewal rate is blank, the previous rate is assumed to continue. If the
current mortgage's remaining fixed period is unknown, its entered rate is
assumed unchanged and no fixed-rate expiry is shown for it. Each renewal rate
is held constant for the remaining term; no later renewals are predicted.
These are scenarios, not rate forecasts or lender offers. Repaid loan portions
stop contributing interest/pay-off.

**This is an illustrative tax estimate, not a tax return.** It assumes the whole
home and both eligible debts belong to one tax situation, all relevant income
and deductions remain within the second bracket, and no changes to tax credits
or partner allocation. No moving-year proration, deductible bridging interest,
one-time deductible costs or deduction eligibility assessment. Today's 2026
tax and Hillen assumptions are held constant throughout the projection: future
legislation and future WOZ values are not predicted.

Sources verified when implementing:
- [Belastingdienst: 2026 tax brackets](https://www.belastingdienst.nl/wps/wcm/connect/nl/werk-en-inkomen/content/hoeveel-inkomstenbelasting-betalen)
- [Belastingdienst: standard 0.35% forfait examples](https://www.belastingdienst.nl/wps/wcm/connect/bldcontentnl/belastingdienst/prive/woning/eigenwoningforfait/deel_van_het_jaar_eigen_woning/deel_van_het_jaar_eigen_woning)
- [Belastingdienst: 2026 Wet Hillen, 71.867%](https://www.belastingdienst.nl/wps/wcm/connect/bldcontentnl/belastingdienst/prive/woning/eigenwoningforfait/geen_of_een_kleine_eigenwoningschuld/geen_of_een_kleine_eigenwoningschuld)

## Live rates

The backend calls `https://api.www.ing.nl/interest/v2`, the public endpoint used
by ING's page, with the energy label, active-account option and Amsterdam date.
It generates a matching CSRF cookie/header pair and extracts linear product
`IN003`. None of the mortgage balances, property prices or personal inputs are
sent to ING. Flask is the sole declared dependency.

Successful rates are cached in memory for 15 minutes per label/discount option.
Every automatic update checks this cache; expired entries are fetched again.
Failed requests never present stale or invented rates. ING can change its API;
incompatible responses produce explicit errors.

New monthly payments use unrounded intermediate amounts, rounded for display.
The fixed-period schedule assumes no extra repayment or LTV bracket changes.
Only the fixed period (or mortgage term if shorter) is projected; future rates
are unknown. Fees, insurance and tax benefits are excluded from monthly payments.
This is an independent informational tool, not an ING product or financial advice.

## Tests

```sh
.venv/bin/python -m unittest discover -s tests -v
```

Tests use synthetic rate fixtures. Verify live rates by filling in the app, or:

```sh
.venv/bin/python -c "from rates import fetch_rates; print(fetch_rates('EnergyLabel_A', True))"
```

The development server binds to localhost without authentication. Do not expose
it publicly without a production WSGI server, access controls and rate limiting.
