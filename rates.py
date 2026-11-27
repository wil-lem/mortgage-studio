from __future__ import annotations

import json
import math
import secrets
import threading
import time
from datetime import datetime, timezone
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

SOURCE_URL = "https://www.ing.nl/particulier/hypotheek/actuele-hypotheekrente"
API_URL = "https://api.www.ing.nl/interest/v2"
ENERGY_LABELS = {
    "EnergyLabel_A++++_With_EPG": "A++++ met Energie Prestatie Garantie",
    "EnergyLabel_A++++": "A++++",
    "EnergyLabel_A+++": "A+++",
    "EnergyLabel_A++": "A++",
    "EnergyLabel_A+": "A+",
    "EnergyLabel_A": "A",
    "EnergyLabel_B": "B",
    "EnergyLabel_C": "C",
    "EnergyLabel_D": "D",
    "EnergyLabel_E": "E",
    "EnergyLabel_F": "F",
    "EnergyLabel_G": "G",
    "EnergyLabel_Not_Possible": "Energielabel niet mogelijk",
    "EnergyLabel_Not_Available": "Energielabel niet beschikbaar",
}
CACHE_SECONDS = 900


class RateError(RuntimeError):
    pass


def finite_number(value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("Expected a number.")
    try:
        result = float(value)
    except OverflowError as exc:
        raise ValueError("The entered number is too large.") from exc
    if not math.isfinite(result):
        raise ValueError("Expected a finite number.")
    return result


def parse_rates(payload: Any) -> list[dict[str, Any]]:
    """Keep ING's intervals intact; never infer discounts from another label."""
    try:
        products = payload["fixedInterestRates"]
        product = next(item for item in products if item["hdnProductCode"] == "IN003")
        rows = []
        for period in product["revisionPeriods"]:
            months = period["revisionPeriodMonths"]
            if isinstance(months, bool) or not isinstance(months, int) or months <= 0:
                raise ValueError("Invalid fixed period.")
            brackets = []
            last_upper = 0.0
            for item in period["loanToValueRanges"]:
                interval = item["ltvInterval"]
                lower = finite_number(interval.get("fromExcluding", 0))
                upper = interval.get("toIncluding")
                upper = None if upper is None else finite_number(upper)
                rate = finite_number(item["interestRate"])
                if lower != last_upper or (upper is not None and upper <= lower) or rate < 0:
                    raise ValueError("Invalid rate interval.")
                if last_upper == math.inf:
                    raise ValueError("Interval after open-ended bracket.")
                last_upper = math.inf if upper is None else upper
                brackets.append({"lower": lower, "upper": upper, "rate": rate})
            nhg = finite_number(period["interestRateForNhg"])
            if not brackets or last_upper != math.inf or nhg < 0:
                raise ValueError("Incomplete rate table.")
            rows.append({"months": months, "nhg": nhg, "brackets": brackets})
        if not rows or len({row["months"] for row in rows}) != len(rows):
            raise ValueError("Missing or duplicate periods.")
        return sorted(rows, key=lambda row: row["months"])
    except (KeyError, TypeError, ValueError, StopIteration) as exc:
        raise RateError("ING returned an unrecognized rate table. No rates were estimated.") from exc


def fetch_rates(energy_label: str, active_customer: bool) -> dict[str, Any]:
    if energy_label not in ENERGY_LABELS or not isinstance(active_customer, bool):
        raise ValueError("Select a supported energy label and account discount.")
    calculation_date = datetime.now(ZoneInfo("Europe/Amsterdam")).date().isoformat()
    token = secrets.token_urlsafe(32)
    body = {
        "energyLabel": energy_label,
        "isActiveCustomer": str(active_customer).lower(),
        "calculationDate": calculation_date,
    }
    # The public endpoint uses the double-submit CSRF cookie/header convention.
    request = Request(
        API_URL,
        data=json.dumps(body).encode("utf-8"),
        headers={
            "Accept": "application/json",
            "Content-Type": "application/json",
            "Origin": "https://www.ing.nl",
            "Referer": "https://www.ing.nl/",
            "X-XSRF-TOKEN": token,
            "Cookie": f"XSRF-TOKEN={token}",
        },
        method="POST",
    )
    try:
        with urlopen(request, timeout=30) as response:
            payload = json.load(response)
    except HTTPError as exc:
        raise RateError(f"ING refused the rate request (HTTP {exc.code}). Please retry later.") from exc
    except (URLError, TimeoutError, OSError) as exc:
        raise RateError("Unable to reach ING's live rates. Check your connection and retry.") from exc
    except (ValueError, UnicodeError) as exc:
        raise RateError("ING returned an unreadable rate response. Please retry later.") from exc
    return {
        "rows": parse_rates(payload),
        "energy_label": energy_label,
        "active_customer": active_customer,
        "calculation_date": calculation_date,
        "fetched_at": datetime.now(timezone.utc).isoformat(),
        "source": SOURCE_URL,
        "repayment": "Lineair",
    }


class RateService:
    def __init__(self) -> None:
        self._cache: dict[tuple[str, bool], tuple[float, dict[str, Any]]] = {}
        self._lock = threading.Lock()

    def get(self, energy_label: str, active_customer: bool, refresh: bool = False) -> dict[str, Any]:
        if energy_label not in ENERGY_LABELS or not isinstance(active_customer, bool):
            raise ValueError("Select a supported energy label and account discount.")
        key = (energy_label, active_customer)
        with self._lock:
            cached = self._cache.get(key)
            if not refresh and cached and time.monotonic() - cached[0] < CACHE_SECONDS:
                return cached[1]
            result = fetch_rates(energy_label, active_customer)
            self._cache[key] = (time.monotonic(), result)
            return result
