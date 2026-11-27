from __future__ import annotations

from calendar import monthrange
from datetime import date, datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any
from zoneinfo import ZoneInfo

from rates import finite_number

FINANCING_FEES = {
    "transfer_deed": ("Transfer deed", 800),
    "advice_fee": ("Advice fee", 2450),
    "processing_fee": ("Processing fee (mortgage)", 750),
    "valuation_fee": ("Market value report", 635),
    "bridging_fee": ("Bridging loan fee", 635),
    "mortgage_deed": ("Mortgage deed", 800),
}


def calculate_financing(data: dict[str, Any]) -> dict[str, Any]:
    cent = Decimal("0.01")

    def amount(key: str) -> Decimal:
        value = finite_number(data[key])
        if value < 0 or value > 1_000_000_000:
            raise ValueError("Financing amounts must be between zero and 1 billion euros.")
        try:
            return Decimal(str(value)).quantize(cent, rounding=ROUND_HALF_UP)
        except InvalidOperation as exc:
            raise ValueError("Enter a valid financing amount.") from exc

    required = {"purchase_price", "sale_price", "current_balance", "selling_costs", "savings", "carry_existing", "fees"}
    if not required <= data.keys() or not isinstance(data["fees"], dict):
        raise ValueError("Complete all financing fields and costs.")
    if not isinstance(data["carry_existing"], bool):
        raise ValueError("Select a valid mortgage carry-over option.")
    if not set(FINANCING_FEES) <= data["fees"].keys():
        raise ValueError("Complete all purchase and mortgage fees.")
    purchase, sale, balance, selling, savings = (
        amount(key) for key in ("purchase_price", "sale_price", "current_balance", "selling_costs", "savings")
    )
    if purchase <= 0:
        raise ValueError("The new home's purchase price must be greater than zero.")
    fees = {}
    for key in FINANCING_FEES:
        value = finite_number(data["fees"][key])
        if not 0 <= value <= 1_000_000_000:
            raise ValueError("Fees must be between zero and 1 billion euros.")
        fees[key] = Decimal(str(value)).quantize(cent, rounding=ROUND_HALF_UP)
    tax = (purchase * Decimal("0.02")).quantize(cent, rounding=ROUND_HALF_UP)
    purchase_costs = tax + fees["transfer_deed"]
    mortgage_costs = sum(value for key, value in fees.items() if key != "transfer_deed")
    costs = purchase + purchase_costs + mortgage_costs
    equity = sale - balance - selling
    shortfall = max(-equity, Decimal(0))
    equity_available = max(equity, Decimal(0))
    funding_cost = costs + shortfall
    bridge_estimate = max(
        (sale * Decimal("0.90")).quantize(cent, rounding=ROUND_HALF_UP) - balance - selling,
        Decimal(0),
    )
    bridge_used = min(bridge_estimate, max(funding_cost - savings, Decimal(0)))
    bridge_rate = finite_number(data.get("bridge_rate", 5.02))
    bridge_months = data.get("bridge_months", 3)
    if not 0 <= bridge_rate <= 100:
        raise ValueError("Bridging annual interest rate must be between 0 and 100 percent.")
    if isinstance(bridge_months, bool) or not isinstance(bridge_months, int) or not 1 <= bridge_months <= 120:
        raise ValueError("Bridging duration must be a whole number between 1 and 120 months.")
    monthly_bridge_interest = bridge_used * Decimal(str(bridge_rate)) / Decimal(1200)
    bridge_interest_total = (monthly_bridge_interest * bridge_months).quantize(cent, rounding=ROUND_HALF_UP)

    def structure(source: Decimal) -> dict[str, float]:
        mortgage = max(funding_cost - savings - source, Decimal(0))
        carried = min(balance, mortgage) if data["carry_existing"] else Decimal(0)
        return {
            "mortgage": float(mortgage),
            "carried_mortgage": float(carried),
            "new_mortgage": float(mortgage - carried),
            "surplus": float(max(savings + source - funding_cost, Decimal(0))),
        }

    return {
        "purchase_price": float(purchase),
        "sale_price": float(sale),
        "current_balance": float(balance),
        "selling_costs": float(selling),
        "savings": float(savings),
        "transfer_tax": float(tax),
        "fees": {key: float(value) for key, value in fees.items()},
        "purchase_costs": float(purchase_costs),
        "mortgage_costs": float(mortgage_costs),
        "total_costs": float(costs),
        "sale_equity": float(equity),
        "sale_shortfall": float(shortfall),
        "funding_cost": float(funding_cost),
        "equity_available": float(equity_available),
        "bridge_estimate": float(bridge_estimate),
        "bridge_used": float(bridge_used),
        "bridge_rate": bridge_rate,
        "bridge_months": bridge_months,
        "bridge_monthly_interest": float(monthly_bridge_interest.quantize(cent, rounding=ROUND_HALF_UP)),
        "bridge_total_interest": float(bridge_interest_total),
        "bridge_total_cost": float(bridge_interest_total + fees["bridging_fee"]),
        "total_costs_with_bridge_interest": float(costs + bridge_interest_total),
        "before_sale": structure(bridge_used),
        "after_sale": structure(equity_available),
    }


def monthly_anniversary(start: date, months: int) -> date:
    month_index = start.year * 12 + start.month - 1 + months
    year, month = divmod(month_index, 12)
    month += 1
    if year > 9999:
        raise ValueError("The mortgage end date is outside the supported date range.")
    return date(year, month, min(start.day, monthrange(year, month)[1]))


def calculate_existing(
    start_date: str,
    annual_rate: float,
    current_amount: float,
    term_years: int,
    *,
    as_of: date | None = None,
) -> dict[str, Any]:
    if not isinstance(start_date, str):
        raise ValueError("Enter the original start date as YYYY-MM-DD.")
    try:
        start = date.fromisoformat(start_date)
    except ValueError as exc:
        raise ValueError("Enter a valid original start date as YYYY-MM-DD.") from exc
    if start.isoformat() != start_date:
        raise ValueError("Enter the original start date as YYYY-MM-DD.")
    today = as_of if as_of is not None else datetime.now(ZoneInfo("Europe/Amsterdam")).date()
    if start > today:
        raise ValueError("The existing mortgage start date cannot be in the future.")
    rate = finite_number(annual_rate)
    balance = finite_number(current_amount)
    if not 0 <= rate <= 100:
        raise ValueError("Annual interest rate must be between 0 and 100 percent.")
    if balance <= 0:
        raise ValueError("Today's outstanding balance must be greater than zero.")
    if isinstance(term_years, bool) or not isinstance(term_years, int) or not 1 <= term_years <= 40:
        raise ValueError("Original mortgage term must be a whole number between 1 and 40 years.")
    total_months = term_years * 12
    maturity = monthly_anniversary(start, total_months)
    if today >= maturity:
        raise ValueError("This mortgage has reached its end date. Check the start date and original term.")
    elapsed = (today.year - start.year) * 12 + today.month - start.month
    if monthly_anniversary(start, elapsed) > today:
        elapsed -= 1
    remaining = total_months - elapsed
    principal = balance / remaining
    interest = balance * (rate / 1200)
    payment = finite_number(principal + interest)
    return {
        "repayment": "Lineair",
        "start_date": start.isoformat(),
        "as_of": today.isoformat(),
        "end_date": maturity.isoformat(),
        "next_payment_date": monthly_anniversary(start, elapsed + 1).isoformat(),
        "annual_rate": rate,
        "current_amount": balance,
        "term_years": term_years,
        "elapsed_months": elapsed,
        "remaining_months": remaining,
        "monthly_principal": round(principal, 2),
        "monthly_interest": round(interest, 2),
        "monthly_payment": round(payment, 2),
    }


def calculate(
    rates: dict[str, Any],
    principal: float,
    property_value: float,
    term_years: int,
    fixed_months: int,
    nhg: bool,
    *,
    total_mortgage: float | None = None,
) -> dict[str, Any]:
    principal = finite_number(principal)
    property_value = finite_number(property_value)
    if principal <= 0 or property_value <= 0:
        raise ValueError("Mortgage amount and property value must be greater than zero.")
    if isinstance(term_years, bool) or not isinstance(term_years, int) or not 1 <= term_years <= 40:
        raise ValueError("Mortgage term must be a whole number between 1 and 40 years.")
    if isinstance(fixed_months, bool) or not isinstance(fixed_months, int):
        raise ValueError("Select a valid fixed-rate period.")
    if not isinstance(nhg, bool):
        raise ValueError("Select a valid NHG option.")
    period = next((row for row in rates["rows"] if row["months"] == fixed_months), None)
    if period is None:
        raise ValueError("This fixed-rate period is not available from ING.")
    secured_amount = principal if total_mortgage is None else finite_number(total_mortgage)
    if secured_amount < principal:
        raise ValueError("Total mortgage cannot be smaller than the new mortgage portion.")
    ltv = finite_number(secured_amount / property_value * 100)
    if nhg:
        rate = period["nhg"]
        bracket = "NHG"
    else:
        selected = next(
            (
                item for item in period["brackets"]
                if ltv > item["lower"] and (item["upper"] is None or ltv <= item["upper"])
            ),
            None,
        )
        if selected is None:
            raise ValueError("No rate is available for this loan-to-value ratio.")
        rate = selected["rate"]
        bracket = f"<= {selected['upper']:g}%" if selected["upper"] is not None else f"> {selected['lower']:g}%"
    months = term_years * 12
    monthly_principal = principal / months
    monthly_rate = rate / 1200
    covered_months = min(fixed_months, months)
    schedule = []
    for index in range(covered_months):
        balance = max(0, principal - index * monthly_principal)
        interest = balance * monthly_rate
        schedule.append({
            "month": index + 1,
            "principal": round(monthly_principal, 2),
            "interest": round(interest, 2),
            "payment": round(monthly_principal + interest, 2),
            "balance": round(max(0, balance - monthly_principal), 2),
        })
    total_interest = finite_number(
        principal * (monthly_rate * covered_months * (1 - (covered_months - 1) / (2 * months)))
    )
    return {
        "annual_rate": rate,
        "ltv": round(ltv, 2),
        "bracket": bracket,
        "monthly_principal": round(monthly_principal, 2),
        "first_payment": schedule[0]["payment"],
        "last_fixed_payment": schedule[-1]["payment"],
        "interest_fixed_period": round(total_interest, 2),
        "remaining_balance": schedule[-1]["balance"],
        "covered_months": covered_months,
        "schedule": schedule,
    }
