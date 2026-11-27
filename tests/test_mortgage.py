import copy
import io
import json
import unittest
from datetime import date
from urllib.error import HTTPError, URLError
from unittest.mock import patch

from app import app
from calculator import FINANCING_FEES, calculate, calculate_existing, calculate_financing
from rates import RateError, RateService, fetch_rates, parse_rates
from tax import calculate_tax


def fixture():
    return {
        "fixedInterestRates": [{
            "hdnProductCode": "IN003",
            "revisionPeriods": [{
                "revisionPeriodMonths": 120,
                "interestRateForNhg": 3.5,
                "loanToValueRanges": [
                    {"ltvInterval": {"toIncluding": 80}, "interestRate": 4.0},
                    {"ltvInterval": {"fromExcluding": 80, "toIncluding": 100}, "interestRate": 4.5},
                    {"ltvInterval": {"fromExcluding": 100}, "interestRate": 5.0},
                ],
            }],
        }],
    }


def rate_data():
    return {
        "rows": parse_rates(fixture()),
        "energy_label": "EnergyLabel_A",
        "active_customer": True,
        "calculation_date": "2026-01-01",
        "fetched_at": "2026-01-01T00:00:00+00:00",
        "source": "https://www.ing.nl/particulier/hypotheek/actuele-hypotheekrente",
        "repayment": "Lineair",
    }


def financing_data():
    return {
        "purchase_price": 800000,
        "sale_price": 600000,
        "current_balance": 204950,
        "selling_costs": 0,
        "savings": 0,
        "carry_existing": True,
        "fees": {key: value for key, (_, value) in FINANCING_FEES.items()},
    }


class PriceComparisonTests(unittest.TestCase):
    def payload(self):
        return {
            "financing": financing_data(), "property_value": 500000, "term_years": 30,
            "fixed_months": 120, "tax": {"woz_value": 750000, "forfait_percent": 0.35,
                "deduction_years": 15, "old_loan": {"rate": 2, "months": 240, "fixed_months": 240}},
        }

    @patch("app.service.get")
    def test_each_point_matches_standalone_estimate(self, get):
        data = self.payload()
        get.return_value = rate_data()
        points = app.test_client().post("/api/price-comparison", json=data).get_json()["points"]
        get.assert_called_once()
        self.assertEqual([p["purchase_price"] for p in points], list(range(680000, 1080001, 40000)))
        for p in points:
            scenario = calculate_financing({**data["financing"], "purchase_price": p["purchase_price"]})["after_sale"]
            rate = calculate(rate_data(), scenario["new_mortgage"], 500000, 30, 120, False,
                             total_mortgage=scenario["mortgage"])["annual_rate"]
            expected = calculate_tax({**data["tax"],
                "old_loan": {**data["tax"]["old_loan"], "balance": scenario["carried_mortgage"]},
                "new_loan": {"balance": scenario["new_mortgage"], "rate": rate, "months": 360, "fixed_months": 120}})
            self.assertEqual(p["net_payment"], expected["first"]["net_payment"])

    @patch("app.service.get")
    def test_no_borrowing_needs_no_rates(self, get):
        data = self.payload()
        data["financing"]["savings"] = 1000000
        points = app.test_client().post("/api/price-comparison", json=data).get_json()["points"]
        self.assertEqual(len({p["net_payment"] for p in points}), 1)
        get.assert_not_called()


class FinancingTests(unittest.TestCase):
    def test_default_bridging_interest_and_total_costs(self):
        result = calculate_financing(financing_data())
        self.assertEqual(result["bridge_rate"], 5.02)
        self.assertEqual(result["bridge_months"], 3)
        self.assertEqual(result["bridge_monthly_interest"], 1401.63)
        self.assertEqual(result["bridge_total_interest"], 4204.88)
        self.assertEqual(result["bridge_total_cost"], 4839.88)
        self.assertEqual(result["total_costs_with_bridge_interest"], 826274.88)
        self.assertEqual(result["total_costs"], 822070)
        self.assertEqual(result["after_sale"]["mortgage"], 427020)

    def test_custom_bridging_rate_and_duration(self):
        data = financing_data()
        data.update(bridge_rate=6, bridge_months=6)
        result = calculate_financing(data)
        self.assertEqual(result["bridge_monthly_interest"], 1675.25)
        self.assertEqual(result["bridge_total_interest"], 10051.5)
        self.assertEqual(result["bridge_total_cost"], 10686.5)

    def test_zero_rate_or_no_bridge_keeps_fee_separate(self):
        for changes in ({"bridge_rate": 0}, {"savings": 900000}, {"sale_price": 100000}):
            data = financing_data()
            data.update(changes)
            with self.subTest(changes=changes):
                result = calculate_financing(data)
                self.assertEqual(result["bridge_monthly_interest"], 0)
                self.assertEqual(result["bridge_total_interest"], 0)
                self.assertEqual(result["bridge_total_cost"], 635)
                self.assertEqual(result["total_costs_with_bridge_interest"], result["total_costs"])

    def test_invalid_bridging_options(self):
        for key, value in (
            ("bridge_rate", -1), ("bridge_rate", 101), ("bridge_rate", float("nan")),
            ("bridge_rate", True), ("bridge_rate", "5.02"), ("bridge_rate", None),
            ("bridge_months", 0), ("bridge_months", 121), ("bridge_months", 3.5),
            ("bridge_months", True), ("bridge_months", "3"), ("bridge_months", None),
        ):
            data = financing_data()
            data[key] = value
            with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                calculate_financing(data)

    def test_exact_example_costs_and_before_sale_structure(self):
        result = calculate_financing(financing_data())
        self.assertEqual(result["transfer_tax"], 16000)
        self.assertEqual(result["purchase_costs"], 16800)
        self.assertEqual(result["mortgage_costs"], 5270)
        self.assertEqual(result["total_costs"], 822070)
        self.assertEqual(result["bridge_estimate"], 335050)
        self.assertEqual(result["before_sale"]["mortgage"], 487020)
        self.assertEqual(result["before_sale"]["surplus"], 0)
        self.assertEqual(result["before_sale"]["carried_mortgage"], 204950)
        self.assertEqual(result["before_sale"]["new_mortgage"], 282070)
        self.assertEqual(result["sale_equity"], 395050)
        self.assertEqual(result["after_sale"]["mortgage"], 427020)
        self.assertEqual(result["after_sale"]["new_mortgage"], 222070)

    def test_savings_selling_costs_and_no_carry(self):
        data = financing_data()
        data.update(savings=50000, selling_costs=10000, carry_existing=False)
        result = calculate_financing(data)
        self.assertEqual(result["sale_equity"], 385050)
        self.assertEqual(result["bridge_estimate"], 325050)
        self.assertEqual(result["after_sale"]["mortgage"], 387020)
        self.assertEqual(result["after_sale"]["carried_mortgage"], 0)
        self.assertEqual(result["after_sale"]["new_mortgage"], 387020)

    def test_negative_equity_is_explicit_extra_funding(self):
        data = financing_data()
        data.update(sale_price=100000, current_balance=150000, selling_costs=5000)
        result = calculate_financing(data)
        self.assertEqual(result["sale_equity"], -55000)
        self.assertEqual(result["sale_shortfall"], 55000)
        self.assertEqual(result["bridge_estimate"], 0)
        self.assertEqual(result["funding_cost"], 877070)
        self.assertEqual(result["after_sale"]["mortgage"], 877070)

    def test_carry_and_bridge_capped_at_required_funding(self):
        data = financing_data()
        data.update(purchase_price=100000)
        result = calculate_financing(data)
        self.assertEqual(result["bridge_used"], result["funding_cost"])
        self.assertEqual(result["before_sale"]["mortgage"], 0)
        self.assertEqual(result["after_sale"]["mortgage"], 0)
        self.assertEqual(result["after_sale"]["carried_mortgage"], 0)
        self.assertEqual(result["after_sale"]["surplus"], 286980)
        data.update(savings=900000)
        result = calculate_financing(data)
        self.assertEqual(result["bridge_used"], 0)
        self.assertEqual(result["before_sale"]["surplus"], 791930)

    def test_each_scenario_balances_without_double_counting_equity(self):
        for savings in (0, 10000, 900000):
            for price in (100000, 600000):
                data = financing_data()
                data.update(savings=savings, sale_price=price)
                result = calculate_financing(data)
                for key, source in (("before_sale", result["bridge_used"]), ("after_sale", result["equity_available"])):
                    scenario = result[key]
                    self.assertEqual(
                        result["funding_cost"] + scenario["surplus"],
                        savings + source + scenario["mortgage"],
                    )
                    self.assertEqual(scenario["mortgage"], scenario["carried_mortgage"] + scenario["new_mortgage"])

    def test_tax_changes_with_purchase_price_and_fees_are_editable(self):
        data = financing_data()
        data["purchase_price"] = 500000.25
        data["fees"]["bridging_fee"] = 0
        result = calculate_financing(data)
        self.assertEqual(result["transfer_tax"], 10000.01)
        self.assertEqual(result["mortgage_costs"], 4635)
        self.assertEqual(result["total_costs"], 515435.26)

    def test_invalid_inputs(self):
        for key, value in (
            ("purchase_price", 0), ("sale_price", -1), ("sale_price", "600000"),
            ("current_balance", float("inf")), ("savings", True),
            ("selling_costs", 1000000001), ("carry_existing", "true"), ("fees", {}),
        ):
            data = financing_data()
            data[key] = value
            with self.subTest(key=key), self.assertRaises(ValueError):
                calculate_financing(data)
        for value in (-1, None, float("nan"), "800"):
            data = financing_data()
            data["fees"]["transfer_deed"] = value
            with self.subTest(fee=value), self.assertRaises(ValueError):
                calculate_financing(data)


class ParserTests(unittest.TestCase):
    def test_only_linear_product(self):
        payload = fixture()
        other = copy.deepcopy(payload["fixedInterestRates"][0])
        other["hdnProductCode"] = "IN002"
        other["revisionPeriods"][0]["interestRateForNhg"] = 9
        payload["fixedInterestRates"].insert(0, other)
        self.assertEqual(parse_rates(payload)[0]["nhg"], 3.5)

    def test_rejects_missing_linear_or_malformed_response(self):
        for value in ({}, None, {"fixedInterestRates": []}):
            with self.subTest(value=value), self.assertRaises(RateError):
                parse_rates(value)

    def test_rejects_nonfinite_and_gaps(self):
        for change in ("nan", "gap", "incomplete"):
            payload = fixture()
            period = payload["fixedInterestRates"][0]["revisionPeriods"][0]
            if change == "nan":
                period["interestRateForNhg"] = float("nan")
            elif change == "gap":
                period["loanToValueRanges"][1]["ltvInterval"]["fromExcluding"] = 81
            else:
                period["loanToValueRanges"].pop()
            with self.subTest(change=change), self.assertRaises(RateError):
                parse_rates(payload)


class CalculatorTests(unittest.TestCase):
    def test_total_secured_mortgage_sets_ltv_not_new_portion(self):
        result = calculate(rate_data(), 100000, 450000, 30, 120, False, total_mortgage=400000)
        self.assertEqual(result["annual_rate"], 4.5)
        self.assertEqual(result["ltv"], 88.89)
        self.assertEqual(result["monthly_principal"], 277.78)
        self.assertEqual(result["first_payment"], 652.78)
        with self.assertRaises(ValueError):
            calculate(rate_data(), 100000, 450000, 30, 120, False, total_mortgage=90000)

    def test_linear_payment_and_fixed_period(self):
        result = calculate(rate_data(), 360000, 450000, 30, 120, False)
        self.assertEqual(result["annual_rate"], 4)
        self.assertEqual(result["monthly_principal"], 1000)
        self.assertEqual(result["first_payment"], 2200)
        self.assertEqual(result["last_fixed_payment"], 1803.33)
        self.assertEqual(result["remaining_balance"], 240000)
        self.assertEqual(result["interest_fixed_period"], 120200)
        self.assertEqual(len(result["schedule"]), 120)

    def test_bracket_boundaries_and_nhg(self):
        for amount, expected in ((360000, 4), (360000.01, 4.5), (450000, 4.5), (450001, 5)):
            with self.subTest(amount=amount):
                self.assertEqual(calculate(rate_data(), amount, 450000, 30, 120, False)["annual_rate"], expected)
        self.assertEqual(calculate(rate_data(), 360000, 450000, 30, 120, True)["annual_rate"], 3.5)

    def test_term_shorter_than_fixed_period(self):
        result = calculate(rate_data(), 12000, 50000, 1, 120, False)
        self.assertEqual(result["covered_months"], 12)
        self.assertEqual(result["remaining_balance"], 0)
        self.assertEqual(result["schedule"][-1]["payment"], 1003.33)

    def test_invalid_inputs(self):
        valid = [360000, 450000, 30, 120, False]
        for index, value in ((0, 0), (0, float("inf")), (0, 10**1000), (0, True), (1, -1), (1, 1e-308), (2, 0), (2, 30.5), (2, True), (3, 123), (4, "false")):
            args = valid.copy()
            args[index] = value
            with self.subTest(index=index, value=value), self.assertRaises(ValueError):
                calculate(rate_data(), *args)


class CacheTests(unittest.TestCase):
    @patch("rates.fetch_rates")
    def test_cache_options_and_refresh(self, fetch):
        fetch.return_value = rate_data()
        service = RateService()
        service.get("EnergyLabel_A", True)
        service.get("EnergyLabel_A", True)
        self.assertEqual(fetch.call_count, 1)
        service.get("EnergyLabel_A", False)
        service.get("EnergyLabel_B", True)
        service.get("EnergyLabel_A", True, refresh=True)
        self.assertEqual(fetch.call_count, 4)

    @patch("rates.time.monotonic")
    @patch("rates.fetch_rates")
    def test_expired_rates_not_used_on_failure(self, fetch, clock):
        fetch.return_value = rate_data()
        clock.return_value = 0
        service = RateService()
        service.get("EnergyLabel_A", True)
        clock.return_value = 901
        fetch.side_effect = RateError("ING unavailable")
        with self.assertRaises(RateError):
            service.get("EnergyLabel_A", True)


class ExistingMortgageTests(unittest.TestCase):
    def test_outstanding_balance_over_remaining_original_term(self):
        result = calculate_existing("2016-11-08", 2.4, 180000, 30, as_of=date(2026, 11, 8))
        self.assertEqual(result["elapsed_months"], 120)
        self.assertEqual(result["remaining_months"], 240)
        self.assertEqual(result["monthly_principal"], 750)
        self.assertEqual(result["monthly_interest"], 360)
        self.assertEqual(result["monthly_payment"], 1110)
        self.assertEqual(result["end_date"], "2046-11-08")
        self.assertEqual(result["next_payment_date"], "2026-12-08")

    def test_before_on_and_after_monthly_payment_day(self):
        for day, months, next_date in (
            (7, 241, "2026-11-08"),
            (8, 240, "2026-12-08"),
            (9, 240, "2026-12-08"),
        ):
            result = calculate_existing("2016-11-08", 2, 180000, 30, as_of=date(2026, 11, day))
            with self.subTest(day=day):
                self.assertEqual(result["remaining_months"], months)
                self.assertEqual(result["next_payment_date"], next_date)

    def test_month_end_anniversaries_do_not_drift(self):
        result = calculate_existing("2025-01-31", 0, 11000, 1, as_of=date(2025, 2, 28))
        self.assertEqual(result["remaining_months"], 11)
        self.assertEqual(result["next_payment_date"], "2025-03-31")
        self.assertEqual(result["monthly_interest"], 0)
        self.assertEqual(result["monthly_principal"], 1000)
        self.assertEqual(result["monthly_payment"], 1000)
        self.assertEqual(result["end_date"], "2026-01-31")

    def test_leap_day_maturity_and_final_remaining_payment(self):
        result = calculate_existing("2024-02-29", 3, 1000, 1, as_of=date(2025, 2, 27))
        self.assertEqual(result["remaining_months"], 1)
        self.assertEqual(result["end_date"], "2025-02-28")
        self.assertEqual(result["monthly_principal"], 1000)
        self.assertEqual(result["monthly_interest"], 2.5)
        self.assertEqual(result["monthly_payment"], 1002.5)

    def test_start_today_uses_full_original_term(self):
        result = calculate_existing("2026-11-08", 2, 120000, 30, as_of=date(2026, 11, 8))
        self.assertEqual(result["elapsed_months"], 0)
        self.assertEqual(result["remaining_months"], 360)
        self.assertEqual(result["monthly_payment"], 533.33)

    def test_invalid_existing_inputs(self):
        valid = ["2016-11-08", 2.4, 180000, 30]
        cases = (
            (0, "not a date"), (0, "2016-02-30"), (0, "20161108"), (0, None),
            (0, "2026-11-09"), (0, "1996-11-08"), (0, "1996-11-07"),
            (1, -1), (1, 101), (1, float("nan")), (1, True),
            (2, 0), (2, -1), (2, "180000"), (2, float("inf")),
            (3, 0), (3, 41), (3, 30.5), (3, True),
        )
        for index, value in cases:
            args = valid.copy()
            args[index] = value
            with self.subTest(index=index, value=value), self.assertRaises(ValueError):
                calculate_existing(*args, as_of=date(2026, 11, 8))

    def test_end_date_overflow_is_validation_error(self):
        with self.assertRaises(ValueError):
            calculate_existing("9990-01-01", 2, 1000, 30, as_of=date(9990, 1, 1))


class RetrievalTests(unittest.TestCase):
    @patch("rates.urlopen")
    def test_public_api_request_matches_page_options(self, open_url):
        open_url.return_value.__enter__.return_value = io.BytesIO(json.dumps(fixture()).encode())
        result = fetch_rates("EnergyLabel_A++++_With_EPG", False)
        request = open_url.call_args.args[0]
        self.assertEqual(request.method, "POST")
        self.assertEqual(request.full_url, "https://api.www.ing.nl/interest/v2")
        body = json.loads(request.data)
        self.assertEqual(body["energyLabel"], "EnergyLabel_A++++_With_EPG")
        self.assertEqual(body["isActiveCustomer"], "false")
        self.assertEqual(body["calculationDate"], result["calculation_date"])
        token = request.get_header("X-xsrf-token")
        self.assertTrue(token)
        self.assertEqual(request.get_header("Cookie"), f"XSRF-TOKEN={token}")
        self.assertEqual(result["repayment"], "Lineair")

    @patch("rates.urlopen")
    def test_transport_and_response_errors(self, open_url):
        for error in (
            HTTPError("https://api.www.ing.nl/interest/v2", 403, "Forbidden", {}, None),
            URLError("Network unavailable"),
            TimeoutError(),
        ):
            open_url.side_effect = error
            with self.subTest(error=error), self.assertRaises(RateError):
                fetch_rates("EnergyLabel_A", True)
        open_url.side_effect = None
        open_url.return_value.__enter__.return_value = io.BytesIO(b"<html>not json</html>")
        with self.assertRaises(RateError):
            fetch_rates("EnergyLabel_A", True)


class WebTests(unittest.TestCase):
    def test_templates_reload_and_include_price_chart_elements(self):
        self.assertTrue(app.jinja_env.auto_reload)
        html = self.client.get("/").data.decode()
        for field in ("price-chart", "price-status", "price-values"):
            self.assertEqual(html.count(f'id="{field}"'), 1)

    @patch("app.service.get", return_value=rate_data())
    def test_financing_automatically_derives_new_principal_and_total_ltv(self, get):
        data = {
            "financing": financing_data(), "property_value": 500000,
            "term_years": 30, "fixed_months": 120, "nhg": False,
        }
        response = self.client.post("/api/calculate", json=data)
        self.assertEqual(response.status_code, 200)
        result = response.json["result"]
        self.assertEqual(result["annual_rate"], 4.5)
        self.assertEqual(result["ltv"], 85.4)
        self.assertEqual(result["monthly_principal"], 616.86)
        self.assertEqual(result["first_payment"], 1449.62)

    @patch("app.service.get", side_effect=RateError("ING unavailable"))
    def test_no_new_borrowing_needs_no_live_rate(self, get):
        financing = financing_data()
        financing["savings"] = 900000
        response = self.client.post("/api/calculate", json={
            "financing": financing, "property_value": 800000,
            "term_years": 30, "fixed_months": 120, "nhg": False,
        })
        self.assertEqual(response.status_code, 200)
        self.assertIsNone(response.json["result"])
        self.assertEqual(response.json["mortgage"]["new_mortgage"], 0)
        get.assert_not_called()

    def test_no_manual_mortgage_input_and_top_house_fields(self):
        html = self.client.get("/").data.decode()
        self.assertNotIn('id="principal"', html)
        self.assertNotIn('id="calculate"', html)
        self.assertEqual(html.count('id="energy-label"'), 1)
        self.assertEqual(html.count('id="property-value"'), 1)
        self.assertLess(html.index('id="property-value"'), html.index('id="mortgage-form"'))

    def test_current_mortgage_inputs_at_top_and_combined_results(self):
        html = self.client.get("/").data.decode()
        self.assertLess(html.index('id="existing-form"'), html.index('id="financing-form"'))
        self.assertNotIn('id="existing-form" hidden', html)
        for field in ("existing-start", "existing-rate", "existing-amount", "existing-term"):
            self.assertEqual(html.count(f'id="{field}"'), 1)
        for field in (
            "combined-payment", "combined-interest", "combined-principal",
            "combined-balance", "combined-existing", "combined-new",
        ):
            self.assertEqual(html.count(f'id="{field}"'), 1)

    def test_automatic_ui_has_single_balance_no_checkboxes_or_buttons(self):
        html = self.client.get("/").data.decode()
        self.assertEqual(html.count('id="existing-amount"'), 1)
        self.assertNotIn('id="sale-balance"', html)
        self.assertNotIn('type="checkbox"', html)
        self.assertNotIn("<button", html)

    def setUp(self):
        app.config["TESTING"] = True
        self.client = app.test_client()

    def test_frontend_defaults(self):
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Lineair / Linear", response.data)
        self.assertIn(b'value="EnergyLabel_A" selected', response.data)
        self.assertEqual(response.data.count(b'<option value="EnergyLabel_'), 14)

    @patch("app.service.get", return_value=rate_data())
    def test_rate_options_and_calculation(self, get):
        response = self.client.get("/api/rates?energy_label=EnergyLabel_B&active_customer=false")
        self.assertEqual(response.status_code, 200)
        get.assert_called_with("EnergyLabel_B", False, False)
        response = self.client.post("/api/calculate", json={
            "principal": 360000, "property_value": 450000, "term_years": 30,
            "fixed_months": 120, "nhg": False,
        })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json["result"]["first_payment"], 2200)

    def test_bad_requests(self):
        for url in (
            "/api/rates?energy_label=invalid",
            "/api/rates?active_customer=maybe",
            "/api/rates?refresh=1",
        ):
            self.assertEqual(self.client.get(url).status_code, 400)
        self.assertEqual(self.client.post("/api/calculate", json={}).status_code, 400)
        self.assertEqual(self.client.post("/api/calculate", json=[]).status_code, 400)
        self.assertEqual(self.client.post("/api/calculate", data="no json").status_code, 415)

    @patch("app.service.get", side_effect=RateError("ING unavailable"))
    @patch("calculator.datetime")
    def test_existing_endpoint_independent_of_ing(self, clock, get):
        clock.now.return_value.date.return_value = date(2026, 11, 8)
        response = self.client.post("/api/calculate-existing", json={
            "start_date": "2016-11-08", "annual_rate": 2.4,
            "current_amount": 180000, "term_years": 30,
        })
        self.assertEqual(response.status_code, 200)
        result = response.json["result"]
        self.assertEqual(result["monthly_interest"], 360)
        self.assertEqual(result["monthly_principal"], 750)
        self.assertEqual(result["monthly_payment"], 1110)
        get.assert_not_called()

    def test_existing_endpoint_validation(self):
        for data in (None, [], {}, {"start_date": "2016-11-08"}):
            with self.subTest(data=data):
                self.assertEqual(self.client.post("/api/calculate-existing", json=data).status_code in (400, 415), True)
        response = self.client.post("/api/calculate-existing", json={
            "start_date": "invalid", "annual_rate": 2.4,
            "current_amount": 180000, "term_years": 30,
        })
        self.assertEqual(response.status_code, 400)
        self.assertIn("start date", response.json["error"])

    @patch("app.service.get", side_effect=RateError("ING unavailable"))
    def test_financing_endpoint_independent_of_ing(self, get):
        response = self.client.post("/api/financing", json=financing_data())
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json["result"]["total_costs"], 822070)
        get.assert_not_called()

    def test_financing_endpoint_validation(self):
        for data in ([], {}, {"purchase_price": 800000}):
            with self.subTest(data=data):
                response = self.client.post("/api/financing", json=data)
                self.assertEqual(response.status_code, 400)
                self.assertIn("error", response.json)
        self.assertEqual(self.client.post("/api/financing", data="not JSON").status_code, 415)

    @patch("app.service.get", side_effect=RateError("Live rates unavailable"))
    def test_rate_failure_is_explicit(self, get):
        with self.assertLogs(app.logger, level="ERROR") as logs:
            response = self.client.get("/api/rates")
        self.assertEqual(response.status_code, 502)
        self.assertEqual(response.json, {"error": "Live rates unavailable"})
        self.assertIn("ING rate retrieval failed", logs.output[0])


if __name__ == "__main__":
    unittest.main()
