from __future__ import annotations

from typing import Any

from rates import finite_number

TAX_RATE_2026 = 0.3756
HILLEN_DEDUCTION_2026 = 0.71867


def calculate_tax(data: dict[str, Any]) -> dict[str, Any]:
    required = {"woz_value", "forfait_percent", "deduction_years", "old_loan", "new_loan"}
    if not required <= data.keys():
        raise ValueError("Complete all tax estimate fields.")
    woz = finite_number(data["woz_value"])
    forfait_percent = finite_number(data["forfait_percent"])
    years = data["deduction_years"]
    if not 0 < woz <= 1_000_000_000:
        raise ValueError("Enter a WOZ value greater than zero and at most 1 billion euros.")
    if not 0 <= forfait_percent <= 10:
        raise ValueError("Enter a forfait percentage between 0 and 10.")
    if isinstance(years, bool) or not isinstance(years, int) or not 0 <= years <= 30:
        raise ValueError("Remaining deduction years must be a whole number between 0 and 30.")

    def loan(value: Any) -> dict[str, float | int]:
        if not isinstance(value, dict) or not {"balance", "rate", "months", "fixed_months"} <= value.keys():
            raise ValueError("Complete the mortgage calculations before calculating tax.")
        balance, rate = finite_number(value["balance"]), finite_number(value["rate"])
        months, fixed = value["months"], value["fixed_months"]
        if not 0 <= balance <= 1_000_000_000 or not 0 <= rate <= 100:
            raise ValueError("Invalid mortgage balance or rate for the tax estimate.")
        if any(isinstance(item, bool) or not isinstance(item, int) or not 1 <= item <= 480 for item in (months, fixed)):
            raise ValueError("Invalid mortgage term for the tax estimate.")
        return {"balance": balance, "rate": rate, "months": months, "fixed_months": fixed}

    old, new = loan(data["old_loan"]), loan(data["new_loan"])
    # New rates are unknown after their fixed period. The entered old rate is assumed fixed.
    horizon = min(new["months"], new["fixed_months"]) if new["balance"] else old["months"]
    if not old["balance"] and not new["balance"]:
        horizon = 1
    annual_forfait = woz * forfait_percent / 100
    monthly_forfait = annual_forfait / 12
    schedule = []
    for index in range(int(horizon)):
        interests = []
        principals = []
        for mortgage in (old, new):
            principal = mortgage["balance"] / mortgage["months"] if index < mortgage["months"] else 0
            balance = max(0, mortgage["balance"] - index * mortgage["balance"] / mortgage["months"])
            principals.append(principal)
            interests.append(balance * mortgage["rate"] / 1200)
        interest = sum(interests)
        principal = sum(principals)
        deductible = interest if index < years * 12 else 0
        hillen = max(monthly_forfait - deductible, 0) * HILLEN_DEDUCTION_2026
        interest_relief = deductible * TAX_RATE_2026
        forfait_tax = (monthly_forfait - hillen) * TAX_RATE_2026
        benefit = interest_relief - forfait_tax
        gross = interest + principal
        schedule.append({
            "month": index + 1,
            "deduction_active": index < years * 12,
            "interest": round(interest, 2),
            "principal": round(principal, 2),
            "gross_payment": round(gross, 2),
            "deductible_interest": round(deductible, 2),
            "interest_relief": round(interest_relief, 2),
            "forfait_tax": round(forfait_tax, 2),
            "tax_benefit": round(benefit, 2),
            "net_payment": round(gross - benefit, 2),
            "net_interest": round(interest - benefit, 2),
        })
    return {
        "tax_year": 2026,
        "tax_rate_percent": TAX_RATE_2026 * 100,
        "hillen_percent": HILLEN_DEDUCTION_2026 * 100,
        "annual_forfait": round(annual_forfait, 2),
        "deduction_months": years * 12,
        "covered_months": horizon,
        "first": schedule[0],
        "last_deductible": schedule[years * 12 - 1] if 0 < years * 12 <= horizon else None,
        "first_after_deduction": schedule[years * 12] if years * 12 < horizon else None,
        "schedule": schedule,
    }
