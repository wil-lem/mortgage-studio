const $ = (id) => document.getElementById(id);
const money = (value) => new Intl.NumberFormat("nl-NL", {style: "currency", currency: "EUR"}).format(value);
const percent = (value) => `${new Intl.NumberFormat("nl-NL", {minimumFractionDigits: 2, maximumFractionDigits: 2}).format(value)}%`;
let currentResult = null;
let existingResult = null;
let currentFinancing = null;
let revision = 0;
let timer;

const draftKey = "mortgage-studio:form:v1";
const fields = document.querySelectorAll("form input[id], form select[id]");

function restoreDraft() {
  try {
    const raw = localStorage.getItem(draftKey);
    if (raw === null) return;
    const draft = JSON.parse(raw);
    if (!draft || typeof draft !== "object" || Array.isArray(draft)) throw new TypeError("Invalid form draft");
    for (const field of fields) {
      const value = draft[field.id];
      if (typeof value !== "string") continue;
      if (field.id === "fixed-months" && /^[1-9]\d{0,2}$/.test(value)) {
        // Keep the saved period until live rates confirm which periods are available.
        field.add(new Option(`${Number(value) / 12} years (saved)`, value));
      }
      if (field.tagName !== "SELECT" || Array.from(field.options).some(option => option.value === value)) {
        field.value = value;
      }
    }
  } catch (error) {
    if (!(error instanceof DOMException || error instanceof SyntaxError || error instanceof TypeError)) throw error;
    $("draft-status").textContent = "Saved entries could not be restored. You can still use the calculator.";
  }
}

function saveDraft() {
  try {
    localStorage.setItem(draftKey, JSON.stringify(Object.fromEntries(Array.from(fields, field => [field.id, field.value]))));
    $("draft-status").textContent = "Entries saved in this browser. Clear this site's browser data to forget them.";
  } catch (error) {
    if (!(error instanceof DOMException)) throw error;
    $("draft-status").textContent = "This browser could not save your entries. Refreshing may clear them.";
  }
}

async function api(url, body) {
  const response = await fetch(url, body === undefined ? undefined : {
    method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(body),
  });
  let data;
  try {
    data = await response.json();
  } catch {
    throw new Error("The server returned an unreadable response. Edit a value to retry.");
  }
  if (!response.ok) throw new Error(data.error || `Request failed (${response.status}).`);
  return data;
}

function cell(row, text, header = false) {
  const element = document.createElement(header ? "th" : "td");
  element.textContent = text;
  row.append(element);
}

function clearResults() {
  currentResult = existingResult = currentFinancing = null;
  for (const id of [
    "first-payment", "annual-rate", "monthly-principal", "ltv", "total-interest",
    "remaining-balance", "chart-end", "derived-principal", "derived-total",
    "existing-payment", "existing-interest", "existing-principal", "existing-annual-rate",
    "existing-months", "existing-end", "combined-payment", "combined-interest",
    "combined-principal", "combined-balance", "combined-existing", "combined-new",
    "tax-net-payment", "tax-interest-relief", "tax-benefit", "tax-net-interest",
    "tax-forfait", "tax-forfait-tax", "tax-last-deductible", "tax-after-deduction",
  ]) $(id).textContent = "—";
  for (const id of ["error", "existing-error", "financing-error", "tax-error"]) $(id).hidden = true;
  $("tax-table").querySelector("tbody").replaceChildren();
  $("milestones-table").querySelector("tbody").replaceChildren();
  $("milestones-status").textContent = "Complete the mortgage and tax details to see milestones.";
  $("tax-status").textContent = "Enter the new home's WOZ value and complete valid mortgage details to estimate net payment.";
  $("payment-chart").replaceChildren();
  $("price-chart").replaceChildren();
  $("price-chart").setAttribute("hidden", "");
  $("price-values").hidden = true;
  $("price-values").querySelector("tbody").replaceChildren();
  $("price-status").textContent = "Complete the mortgage, sale and WOZ details to compare prices.";
  $("financing-breakdown").replaceChildren();
  $("schedule-section").hidden = true;
  $("rate-table").querySelector("thead").replaceChildren();
  $("rate-table").querySelector("tbody").replaceChildren();
  $("rate-footnote").textContent = "Waiting for updated rates.";
  $("chart-period").textContent = "During your fixed-rate period";
  $("combined-status").textContent = "Waiting for updated mortgage and financing results.";
}

function renderRates(data) {
  const select = $("fixed-months");
  const previous = Number(select.value);
  select.replaceChildren();
  for (const row of data.rows) select.append(new Option(`${row.months / 12} ${row.months === 12 ? "year" : "years"}`, row.months));
  select.value = data.rows.some((row) => row.months === previous) ? previous : (data.rows.some((row) => row.months === 120) ? 120 : data.rows[0].months);
  select.disabled = false;
  const head = $("rate-table").querySelector("thead");
  const body = $("rate-table").querySelector("tbody");
  head.replaceChildren();
  body.replaceChildren();
  const header = document.createElement("tr");
  cell(header, "Fixed period", true);
  cell(header, "NHG", true);
  for (const bracket of data.rows[0].brackets) cell(header, bracket.upper === null ? `>${bracket.lower}%` : `≤${bracket.upper}%`, true);
  head.append(header);
  for (const rate of data.rows) {
    const row = document.createElement("tr");
    cell(row, `${rate.months / 12} ${rate.months === 12 ? "year" : "years"}`);
    cell(row, percent(rate.nhg));
    for (const bracket of rate.brackets) cell(row, percent(bracket.rate));
    row.classList.toggle("selected", rate.months === Number(select.value));
    body.append(row);
  }
  $("rate-context").textContent = `Linear mortgage · Energy label ${$("energy-label").selectedOptions[0].textContent} · Including active account discount`;
  $("rate-footnote").textContent = `ING calculation date: ${data.calculation_date} · Retrieved ${new Date(data.fetched_at).toLocaleString()} · Cached for up to 15 minutes. Rates update automatically. NHG rates are reference only.`;
}

function renderExisting(result) {
  existingResult = result;
  for (const [id, key] of [["existing-payment", "monthly_payment"], ["existing-interest", "monthly_interest"], ["existing-principal", "monthly_principal"]]) $(id).textContent = money(result[key]);
  $("existing-annual-rate").textContent = percent(result.annual_rate);
  $("existing-months").textContent = result.remaining_months;
  $("existing-end").textContent = result.end_date;
  $("existing-status").textContent = `Balance as of ${result.as_of} · Next assumed payment ${result.next_payment_date}`;
}

function financeRow(sheet, label, value, total = false) {
  const row = document.createElement("div");
  row.className = `finance-row${total ? " total" : ""}`;
  const caption = document.createElement("span");
  caption.textContent = label;
  const number = document.createElement("strong");
  number.textContent = money(value);
  row.append(caption, number);
  sheet.append(row);
}

function financeHeading(sheet, title) {
  const heading = document.createElement("h3");
  heading.textContent = title;
  sheet.append(heading);
}

function renderFinancing(result) {
  currentFinancing = result;
  const root = $("financing-breakdown");
  const sheet = document.createElement("div");
  sheet.className = "finance-sheet";
  financeHeading(sheet, "Real estate");
  financeRow(sheet, "Purchase price", result.purchase_price);
  financeHeading(sheet, "Purchase related expenses");
  financeRow(sheet, "Stamp duty / transfer tax (2%)", result.transfer_tax);
  financeRow(sheet, "Transfer deed", result.fees.transfer_deed);
  financeRow(sheet, "Total purchase related expenses", result.purchase_costs, true);
  financeHeading(sheet, "Mortgage costs");
  for (const input of document.querySelectorAll("[data-fee]")) {
    if (input.dataset.fee !== "transfer_deed") financeRow(sheet, document.querySelector(`label[for="${input.id}"]`).textContent.replace(" (€)", ""), result.fees[input.dataset.fee]);
  }
  financeRow(sheet, "Total mortgage costs", result.mortgage_costs, true);
  financeHeading(sheet, "Result");
  financeRow(sheet, "Total purchase and financing costs", result.total_costs, true);
  financeHeading(sheet, "Current-home sale");
  financeRow(sheet, "Expected selling price", result.sale_price);
  financeRow(sheet, "Outstanding mortgage to repay", -result.current_balance);
  financeRow(sheet, "Selling costs", -result.selling_costs);
  financeRow(sheet, "Net sale equity", result.sale_equity, true);
  if (result.sale_shortfall > 0) financeRow(sheet, "Sale debt shortfall added to funding needed", result.sale_shortfall);
  financeRow(sheet, "Estimated bridging-loan limit (90%)", result.bridge_estimate);
  financeHeading(sheet, `Bridging loan costs · ${result.bridge_months} months at ${percent(result.bridge_rate)}`);
  financeRow(sheet, "Bridging amount used", result.bridge_used);
  financeRow(sheet, "Monthly bridging interest", result.bridge_monthly_interest);
  financeRow(sheet, `Total interest over ${result.bridge_months} months`, result.bridge_total_interest);
  financeRow(sheet, "Bridging loan fee (already in mortgage costs)", result.fees.bridging_fee);
  financeRow(sheet, "Total bridging cost (interest + fee)", result.bridge_total_cost, true);
  financeRow(sheet, "Total purchase costs including bridging interest", result.total_costs_with_bridge_interest, true);
  root.replaceChildren(sheet);
  const scenarios = document.createElement("div");
  scenarios.className = "finance-scenarios";
  for (const [key, title] of [["before_sale", "Before the sale completes"], ["after_sale", "After the sale completes"]]) {
    const panel = document.createElement("div");
    panel.className = "finance-sheet";
    financeHeading(panel, title);
    financeRow(panel, "Total funding needed", result.funding_cost);
    financeRow(panel, "Own savings", -result.savings);
    financeRow(panel, key === "before_sale" ? "Temporary bridging loan used" : "Net sale proceeds", -(key === "before_sale" ? result.bridge_used : result.equity_available));
    financeRow(panel, "Required mortgage", result[key].mortgage, true);
    financeRow(panel, "Carried-over mortgage portion", result[key].carried_mortgage);
    financeRow(panel, "New mortgage portion", result[key].new_mortgage);
    financeRow(panel, "Surplus", result[key].surplus, true);
    scenarios.append(panel);
  }
  root.append(scenarios);
  $("derived-principal").textContent = money(result.after_sale.new_mortgage);
  $("derived-total").textContent = money(result.after_sale.mortgage);
  $("financing-status").textContent = "Financing updated automatically. Both scenarios balance independently.";
}

function renderNew(result) {
  currentResult = result;
  for (const [id, key] of [["first-payment", "first_payment"], ["monthly-principal", "monthly_principal"], ["total-interest", "interest_fixed_period"], ["remaining-balance", "remaining_balance"]]) $(id).textContent = money(result[key]);
  $("annual-rate").textContent = percent(result.annual_rate);
  $("ltv").textContent = percent(result.ltv);
  $("chart-end").textContent = `Month ${result.covered_months} · ${money(result.last_fixed_payment)}`;
  $("chart-period").textContent = `${result.covered_months / 12} years · ${result.bracket}`;
  const svg = $("payment-chart");
  const ns = "http://www.w3.org/2000/svg";
  const points = result.schedule.map((row, index) => `${5 + index / Math.max(1, result.schedule.length - 1) * 590},${130 - row.payment / result.first_payment * 115}`).join(" ");
  const area = document.createElementNS(ns, "polygon");
  area.setAttribute("points", `5,140 ${points} 595,140`);
  area.setAttribute("fill", "#edf6f3");
  const line = document.createElementNS(ns, "polyline");
  line.setAttribute("points", points);
  line.setAttribute("fill", "none");
  line.setAttribute("stroke", "#087c70");
  line.setAttribute("stroke-width", "3");
  svg.replaceChildren(area, line);
  const body = $("schedule-table").querySelector("tbody");
  body.replaceChildren();
  for (const entry of result.schedule) {
    const row = document.createElement("tr");
    cell(row, entry.month);
    for (const key of ["principal", "interest", "payment", "balance"]) cell(row, money(entry[key]));
    body.append(row);
  }
  $("schedule-section").hidden = false;
}

function updateCombined() {
  if (!currentFinancing) return;
  const scenario = currentFinancing.after_sale;
  if ((scenario.new_mortgage > 0 && !currentResult) || (scenario.carried_mortgage > 0 && !existingResult)) {
    $("combined-status").textContent = "Complete valid mortgage details to see the combined total.";
    return;
  }
  const ratio = scenario.carried_mortgage > 0 ? scenario.carried_mortgage / existingResult.current_amount : 0;
  const round = (value) => Math.round(value * 100) / 100;
  const old = (key) => ratio ? round(existingResult[key] * ratio) : 0;
  const payment = currentResult ? currentResult.first_payment : 0;
  $("combined-payment").textContent = money(old("monthly_payment") + payment);
  $("combined-interest").textContent = money(old("monthly_interest") + (currentResult ? currentResult.schedule[0].interest : 0));
  $("combined-principal").textContent = money(old("monthly_principal") + (currentResult ? currentResult.monthly_principal : 0));
  $("combined-balance").textContent = money(scenario.mortgage);
  $("combined-existing").textContent = money(old("monthly_payment"));
  $("combined-new").textContent = money(payment);
  $("combined-status").textContent = ratio > 0 && ratio < 1
    ? "Partial carry-over estimate; confirm the revised repayment schedule with your lender."
    : "Both mortgages included automatically in the after-sale monthly total.";
}

function showError(id, status, error) {
  $(id).textContent = error.message;
  $(id).hidden = false;
  $(status).textContent = "Calculation failed. Check your values; changing a value retries automatically.";
}

function wholeEuroStep(span, intervals) {
  const target = Math.max(1, span / intervals);
  const unit = 10 ** Math.floor(Math.log10(target));
  const ratio = target / unit;
  return unit * (ratio <= 1 ? 1 : ratio <= 2 ? 2 : ratio <= 5 ? 5 : 10);
}

function renderPriceChart(points, base) {
  const svg = $("price-chart");
  const add = (tag, attrs, text) => {
    const node = document.createElementNS(svg.namespaceURI, tag);
    for (const [key, value] of Object.entries(attrs)) node.setAttribute(key, value);
    if (text !== undefined) node.textContent = text;
    svg.append(node);
    return node;
  };
  const tick = (x, y, text, anchor = "middle") => add("text", {x, y, "text-anchor": anchor, fill: "#425e58"}, text);
  const left = 100, right = 560, top = 42, bottom = 185;
  const marker = 0.3;
  // Fit both sides on a linear price scale even if cent rounding or input limits trim the samples.
  const span = Math.max(1, (base - points[0].purchase_price) / marker, (points.at(-1).purchase_price - base) / (1 - marker));
  const min = base - marker * span, max = base + (1 - marker) * span;
  const x = price => left + (marker + (price - base) / span) * (right - left);
  const payments = points.map(p => p.net_payment);
  const low = Math.min(...payments), high = Math.max(...payments);
  const yStep = wholeEuroStep(high - low, 4);
  const floor = Math.max(0, Math.floor(low / yStep - 0.5) * yStep);
  const ceiling = Math.ceil(high / yStep + 0.5) * yStep;
  const y = payment => bottom - (payment - floor) / (ceiling - floor) * (bottom - top);
  const euros = new Intl.NumberFormat("nl-NL", {maximumFractionDigits: 0});
  const grid = (x1, y1, x2, y2) => add("line", {x1, x2, y1, y2, stroke: "#dce4e4"});
  tick(8, 18, "Expected net monthly payment (€)", "start");
  add("rect", {x: left, y: top, width: right - left, height: bottom - top, fill: "none", stroke: "#dce4e4"});
  for (let payment = floor; payment <= ceiling; payment += yStep) {
    if (payment > floor && payment < ceiling) grid(left, y(payment), right, y(payment));
    tick(left - 6, y(payment) + 5, euros.format(payment), "end");
  }
  const xStep = wholeEuroStep(span, 5);
  for (let price = Math.max(0, Math.ceil(min / xStep) * xStep); price <= max; price += xStep) {
    if (price > min && price < max) grid(x(price), top, x(price), bottom);
    tick(x(price), 207, euros.format(price));
  }
  tick((left + right) / 2, 238, "Basic purchase price (€)");

  const markerX = x(base);
  add("line", {x1: markerX, x2: markerX, y1: top, y2: bottom, stroke: "#a54b18",
    "stroke-width": 2.5, "stroke-dasharray": "1 5", "stroke-linecap": "round"});
  add("text", {x: markerX, y: top - 7, "text-anchor": "middle", fill: "#a54b18"}, "Entered price");
  add("polyline", {
    points: points.map(p => `${x(p.purchase_price)},${y(p.net_payment)}`).join(" "),
    fill: "none", stroke: "#087c70", "stroke-width": 3, "stroke-linejoin": "round",
  });

  const body = $("price-values").querySelector("tbody");
  for (const {purchase_price: price, net_payment: payment} of points) {
    const row = document.createElement("tr");
    cell(row, `${money(price)}${price === base ? " (entered price)" : ""}`);
    cell(row, money(payment));
    body.append(row);
  }
  $("price-status").textContent = `Dotted line: your entered price of ${money(base)}.`;
  svg.removeAttribute("hidden");
  $("price-values").hidden = false;
}

async function updateTax(version, mortgage, query) {
  if (!$("tax-form").checkValidity() || !$("mortgage-form").checkValidity()) {
    $("tax-status").textContent = !$("woz-value").checkValidity()
      ? "Enter the new home's WOZ value above to calculate the net payment."
      : "Complete valid tax estimate inputs above to calculate the net payment.";
    return;
  }
  if (!currentFinancing) {
    $("tax-status").textContent = "Waiting for valid purchase, sale and mortgage details.";
    return;
  }
  const scenario = currentFinancing.after_sale;
  if ((scenario.new_mortgage > 0 && !currentResult) || (scenario.carried_mortgage > 0 && !existingResult)) {
    $("tax-status").textContent = "Waiting for updated mortgage calculations.";
    return;
  }
  const oldMonths = existingResult ? existingResult.remaining_months : 1;
  const newMonths = Number($("term-years").value) * 12;
  const oldFixed = $("existing-fixed-remaining").value;
  const oldRenewal = $("existing-renewal-rate").value;
  const newRenewal = $("new-renewal-rate").value;
  if (scenario.carried_mortgage > 0 && oldRenewal !== "" && oldFixed === "") {
    $("tax-status").textContent = "Enter the months left at the current fixed rate to use its renewal rate.";
    return;
  }
  try {
    const tax = {
      woz_value: Number($("woz-value").value),
      forfait_percent: Number($("forfait-percent").value),
      deduction_years: Number($("deduction-years").value),
      project_full_term: true,
      old_loan: {balance: scenario.carried_mortgage, rate: existingResult ? existingResult.annual_rate : 0, months: oldMonths, fixed_months: oldFixed === "" ? oldMonths : Number(oldFixed),
        ...(oldRenewal === "" ? {} : {renewal_rate: Number(oldRenewal)})},
      new_loan: {balance: scenario.new_mortgage, rate: currentResult ? currentResult.annual_rate : 0, months: newMonths, fixed_months: currentResult ? currentResult.covered_months : 1,
        ...(newRenewal === "" ? {} : {renewal_rate: Number(newRenewal)})},
    };
    const {result} = await api("/api/tax", tax);
    if (version !== revision) return;
    for (const [id, key] of [["tax-net-payment", "net_payment"], ["tax-interest-relief", "interest_relief"], ["tax-benefit", "tax_benefit"], ["tax-net-interest", "net_interest"], ["tax-forfait-tax", "forfait_tax"]]) $(id).textContent = money(result.first[key]);
    $("tax-forfait").textContent = money(result.annual_forfait);
    $("tax-last-deductible").textContent = result.last_deductible ? `Month ${result.last_deductible.month} · ${money(result.last_deductible.net_payment)}` : "Not in this projection";
    $("tax-after-deduction").textContent = result.first_after_deduction ? `Month ${result.first_after_deduction.month} · ${money(result.first_after_deduction.net_payment)}` : "After the projection";
    $("tax-status").textContent = `2026 assumptions · ${result.deduction_months} deduction months for both mortgages · ${result.covered_months} months projected`;
    const milestones = $("milestones-table").querySelector("tbody");
    for (const entry of result.milestones) {
      const row = document.createElement("tr");
      cell(row, entry.date);
      cell(row, entry.event);
      cell(row, money(entry.net_payment));
      milestones.append(row);
    }
    $("milestones-status").textContent = result.milestones.length
      ? "Rates after renewal are estimates; blank renewal rates continue at the previous rate."
      : "No milestones occur during the projected mortgage period.";
    const body = $("tax-table").querySelector("tbody");
    body.replaceChildren();
    for (const entry of result.schedule) {
      const row = document.createElement("tr");
      cell(row, entry.month);
      cell(row, entry.deduction_active ? "Yes" : "Ended");
      for (const key of ["gross_payment", "interest_relief", "forfait_tax", "net_payment"]) cell(row, money(entry[key]));
      body.append(row);
    }
    if (existingResult) {
      $("price-status").textContent = "Comparing purchase prices…";
      try {
        const {points} = await api(`/api/price-comparison?${query}`, {
          ...mortgage, fixed_months: Number($("fixed-months").value) || null, tax,
        });
        if (version === revision) renderPriceChart(points, currentFinancing.purchase_price);
      } catch (error) {
        if (version === revision) $("price-status").textContent = `Price comparison unavailable: ${error.message}`;
      }
    }
  } catch (error) {
    if (version === revision) showError("tax-error", "tax-status", error);
  }
}

async function updateAll(version) {
  const validExisting = $("existing-form").checkValidity();
  const validFinancing = $("financing-form").checkValidity() && $("existing-amount").checkValidity();
  const query = new URLSearchParams({energy_label: $("energy-label").value, active_customer: "true"});
  const fees = Object.fromEntries(Array.from(document.querySelectorAll("[data-fee]"), (input) => [input.dataset.fee, Number(input.value)]));
  const financing = {
    purchase_price: Number($("purchase-price").value), sale_price: Number($("sale-price").value),
    current_balance: Number($("existing-amount").value), selling_costs: Number($("selling-costs").value),
    savings: Number($("own-savings").value), carry_existing: true, fees,
    bridge_rate: Number($("bridge-rate").value), bridge_months: Number($("bridge-months").value),
  };
  const mortgage = {
    financing, property_value: Number($("property-value").value), term_years: Number($("term-years").value),
    fixed_months: Number($("fixed-months").value), nhg: false,
  };
  $("existing-status").textContent = validExisting ? "Updating current mortgage…" : "Enter a valid start date, rate, outstanding balance and original term.";
  $("financing-status").textContent = validFinancing ? "Updating financing…" : "Enter valid home prices, outstanding balance, costs, bridging rate and duration.";
  await Promise.all([
    (async () => {
      if (!validExisting) return;
      try {
        const {result} = await api("/api/calculate-existing", {
          start_date: $("existing-start").value, annual_rate: Number($("existing-rate").value),
          current_amount: Number($("existing-amount").value), term_years: Number($("existing-term").value),
        });
        if (version === revision) renderExisting(result);
      } catch (error) {
        if (version === revision) showError("existing-error", "existing-status", error);
      }
    })(),
    (async () => {
      if (!validFinancing) return;
      try {
        const {result} = await api("/api/financing", financing);
        if (version === revision) renderFinancing(result);
      } catch (error) {
        if (version === revision) showError("financing-error", "financing-status", error);
      }
    })(),
  ]);
  if (version !== revision) return;
  if (currentFinancing && currentFinancing.after_sale.new_mortgage === 0) {
    for (const id of ["first-payment", "monthly-principal", "total-interest", "remaining-balance"]) $(id).textContent = money(0);
    $("status").textContent = "No new borrowing needed. The carried-over mortgage is included in the total.";
    updateCombined();
    await updateTax(version, mortgage, query);
    return;
  }
  $("status").textContent = "Loading current ING rates…";
  try {
    const rates = await api(`/api/rates?${query}`);
    if (version !== revision) return;
    renderRates(rates);
    if (!currentFinancing) {
      $("status").textContent = "Rates loaded. Complete the home and mortgage details for automatic payments.";
      return;
    }
    mortgage.fixed_months = Number($("fixed-months").value);
    const {result, rates: usedRates} = await api(`/api/calculate?${query}`, mortgage);
    if (version !== revision) return;
    renderRates(usedRates);
    renderNew(result);
    $("status").textContent = "All payments updated automatically · Account discount included · LTV rates";
  } catch (error) {
    if (version === revision) showError("error", "status", error);
  }
  if (version === revision) {
    updateCombined();
    await updateTax(version, mortgage, query);
  }
}

function scheduleUpdate() {
  const version = ++revision;
  clearTimeout(timer);
  clearResults();
  $("status").textContent = "Updating automatically…";
  timer = setTimeout(() => updateAll(version), 350);
}

restoreDraft();
for (const form of document.querySelectorAll("form")) {
  form.addEventListener("submit", (event) => { event.preventDefault(); scheduleUpdate(); });
  form.addEventListener("input", () => { saveDraft(); scheduleUpdate(); });
  form.addEventListener("change", saveDraft);
}
scheduleUpdate();
