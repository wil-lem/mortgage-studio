from __future__ import annotations

import os
from datetime import datetime
from zoneinfo import ZoneInfo

from flask import Flask, jsonify, render_template, request, url_for

from calculator import FINANCING_FEES, calculate, calculate_existing, calculate_financing
from rates import ENERGY_LABELS, RateError, RateService
from tax import calculate_tax

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 16_384
app.config["TEMPLATES_AUTO_RELOAD"] = True
service = RateService()


@app.context_processor
def asset_helpers():
    def asset(filename: str) -> str:
        # Version static URLs by mtime so browsers never pair a stale script with a new page.
        path = os.path.join(app.static_folder, filename)
        return url_for("static", filename=filename, v=int(os.path.getmtime(path)))
    return {"asset": asset}


@app.get("/")
def index():
    return render_template("index.html", energy_labels=ENERGY_LABELS, financing_fees=FINANCING_FEES)


def options() -> tuple[str, bool, bool]:
    label = request.args.get("energy_label", "EnergyLabel_A")
    active = request.args.get("active_customer", "true")
    refresh = request.args.get("refresh", "false")
    if label not in ENERGY_LABELS or active not in ("true", "false") or refresh not in ("true", "false"):
        raise ValueError("Invalid energy label or discount option.")
    return label, active == "true", refresh == "true"


@app.get("/api/rates")
def live_rates():
    label, active, refresh = options()
    return jsonify(service.get(label, active, refresh))


@app.post("/api/calculate")
def calculation():
    label, active, _ = options()
    data = request.get_json()
    if not isinstance(data, dict):
        raise ValueError("Enter valid mortgage details.")
    required = {"property_value", "term_years", "fixed_months", "nhg"}
    if not required <= data.keys() or not isinstance(data["nhg"], bool):
        raise ValueError("Complete all mortgage fields.")
    total_mortgage = None
    if "financing" in data:
        if not isinstance(data["financing"], dict):
            raise ValueError("Enter valid financing details.")
        scenario = calculate_financing(data["financing"])["after_sale"]
        principal = scenario["new_mortgage"]
        total_mortgage = scenario["mortgage"]
        if principal == 0:
            return jsonify(result=None, rates=None, mortgage=scenario)
    elif "principal" in data:
        principal = data["principal"]
    else:
        raise ValueError("Complete the financing details to calculate your new mortgage.")
    current = service.get(label, active)
    result = calculate(
        current, principal, data["property_value"],
        data["term_years"], data["fixed_months"], data["nhg"],
        total_mortgage=total_mortgage,
    )
    return jsonify(result=result, rates=current)


@app.post("/api/calculate-existing")
def existing_calculation():
    data = request.get_json()
    required = {"start_date", "annual_rate", "current_amount", "term_years"}
    if not isinstance(data, dict) or not required <= data.keys():
        raise ValueError("Complete all existing mortgage fields.")
    return jsonify(result=calculate_existing(
        data["start_date"], data["annual_rate"], data["current_amount"], data["term_years"],
    ))


@app.post("/api/financing")
def financing():
    data = request.get_json()
    if not isinstance(data, dict):
        raise ValueError("Enter valid financing details.")
    return jsonify(result=calculate_financing(data))


@app.post("/api/tax")
def tax_estimate():
    data = request.get_json()
    if not isinstance(data, dict):
        raise ValueError("Enter valid tax estimate details.")
    if "project_full_term" in data:
        if not isinstance(data["project_full_term"], bool):
            raise ValueError("Select a valid projection option.")
        if data["project_full_term"]:
            data["projection_start"] = datetime.now(ZoneInfo("Europe/Amsterdam")).date().isoformat()
    return jsonify(result=calculate_tax(data))


@app.post("/api/price-comparison")
def price_comparison():
    label, active, _ = options()
    data = request.get_json()
    required = {"financing", "property_value", "term_years", "fixed_months", "tax"}
    if not isinstance(data, dict) or not required <= data.keys() or not isinstance(data["financing"], dict):
        raise ValueError("Complete the financing and mortgage fields to compare prices.")
    tax = data["tax"]
    if not isinstance(tax, dict) or not isinstance(tax.get("old_loan"), dict):
        raise ValueError("Complete the current mortgage and tax details to compare prices.")
    base = calculate_financing(data["financing"])["purchase_price"]
    prices = sorted({max(0.01, min(1_000_000_000, round(base * pct / 100, 2)))
                     for pct in range(85, 136, 5)})
    rates = None
    points = []
    years = data["term_years"]
    if type(years) is not int or not 1 <= years <= 40:
        raise ValueError("Mortgage term must be a whole number between 1 and 40 years.")
    fixed = data["fixed_months"]
    for price in prices:
        scenario = calculate_financing({**data["financing"], "purchase_price": price})["after_sale"]
        new = {"balance": scenario["new_mortgage"], "months": years * 12, "rate": 0, "fixed_months": 1}
        if new["balance"]:
            if rates is None:
                rates = service.get(label, active)
                if fixed is None:  # No period loaded yet when the entered price needs no new loan.
                    periods = [row["months"] for row in rates["rows"]]
                    fixed = 120 if 120 in periods else periods[0]
            mortgage = calculate(rates, new["balance"], data["property_value"], years, fixed, False,
                                 total_mortgage=scenario["mortgage"])
            new.update(rate=mortgage["annual_rate"], fixed_months=mortgage["covered_months"])
        result = calculate_tax({**tax, "new_loan": new,
                                "old_loan": {**tax["old_loan"], "balance": scenario["carried_mortgage"]}})
        points.append({"purchase_price": price, "net_payment": result["first"]["net_payment"]})
    return jsonify(points=points)


@app.errorhandler(ValueError)
def invalid_input(error):
    return jsonify(error=str(error)), 400


@app.errorhandler(RateError)
def unavailable_rates(error):
    app.logger.exception("ING rate retrieval failed")
    return jsonify(error=str(error)), 502


@app.errorhandler(400)
@app.errorhandler(413)
@app.errorhandler(415)
def bad_request(error):
    return jsonify(error=error.description), error.code


@app.errorhandler(500)
def internal_error(error):
    return jsonify(error="An unexpected server error occurred. Please retry."), 500


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5000, use_reloader=True)
