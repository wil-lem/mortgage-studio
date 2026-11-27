import unittest

from app import app
from tax import calculate_tax


def inputs():
    return {
        "woz_value": 800000,
        "forfait_percent": 0.35,
        "deduction_years": 2,
        "old_loan": {"balance": 180000, "rate": 2.4, "months": 240, "fixed_months": 240},
        "new_loan": {"balance": 222070, "rate": 4.4, "months": 360, "fixed_months": 120},
    }


class TaxTests(unittest.TestCase):
    def test_combined_interest_relief_and_one_forfait(self):
        result = calculate_tax(inputs())
        first = result["first"]
        self.assertEqual(result["tax_rate_percent"], 37.56)
        self.assertEqual(result["annual_forfait"], 2800)
        self.assertEqual(result["covered_months"], 120)
        self.assertEqual(first["interest"], 1174.26)
        self.assertEqual(first["principal"], 1366.86)
        self.assertEqual(first["gross_payment"], 2541.12)
        self.assertEqual(first["interest_relief"], 441.05)
        self.assertEqual(first["forfait_tax"], 87.64)
        self.assertEqual(first["tax_benefit"], 353.41)
        self.assertEqual(first["net_payment"], 2187.71)

    def test_exact_expiry_after_two_years_for_both_mortgages(self):
        result = calculate_tax(inputs())
        before, after = result["schedule"][23:25]
        self.assertEqual(before["month"], 24)
        self.assertTrue(before["deduction_active"])
        self.assertGreater(before["interest_relief"], 0)
        self.assertEqual(after["month"], 25)
        self.assertFalse(after["deduction_active"])
        self.assertEqual(after["interest_relief"], 0)
        self.assertEqual(after["deductible_interest"], 0)
        self.assertEqual(after["forfait_tax"], 24.66)
        self.assertGreater(after["net_payment"], before["net_payment"])
        self.assertEqual(result["last_deductible"], before)
        self.assertEqual(result["first_after_deduction"], after)

    def test_zero_years_and_forfait_hillen_charge(self):
        data = inputs()
        data["deduction_years"] = 0
        result = calculate_tax(data)
        self.assertEqual(result["first"]["interest_relief"], 0)
        self.assertEqual(result["first"]["tax_benefit"], -24.66)
        self.assertIsNone(result["last_deductible"])
        self.assertEqual(result["first_after_deduction"]["month"], 1)

    def test_deduction_expiry_beyond_fixed_period_not_projected(self):
        data = inputs()
        data["deduction_years"] = 30
        result = calculate_tax(data)
        self.assertIsNone(result["last_deductible"])
        self.assertIsNone(result["first_after_deduction"])
        self.assertTrue(all(row["deduction_active"] for row in result["schedule"]))

    def test_hillen_for_small_interest(self):
        data = inputs()
        data["old_loan"]["balance"] = 0
        data["new_loan"]["balance"] = 1000
        result = calculate_tax(data)
        first = result["first"]
        self.assertEqual(first["interest_relief"], 1.38)
        self.assertGreater(first["forfait_tax"], first["interest_relief"])
        self.assertLess(first["forfait_tax"], 87.64)
        self.assertLess(first["tax_benefit"], 0)

    def test_old_loan_only_and_payoff_end(self):
        data = inputs()
        data["old_loan"].update(balance=12000, months=12, fixed_months=12)
        data["new_loan"]["balance"] = 0
        result = calculate_tax(data)
        self.assertEqual(result["covered_months"], 12)
        self.assertEqual(result["schedule"][-1]["interest"], 2)
        self.assertEqual(result["schedule"][-1]["principal"], 1000)

    def test_old_loan_repaid_before_new_fixed_period(self):
        data = inputs()
        data["old_loan"].update(balance=12000, months=12, fixed_months=12)
        result = calculate_tax(data)
        month13 = result["schedule"][12]
        self.assertEqual(month13["principal"], 616.86)
        self.assertEqual(month13["interest"], 787.11)

    def test_no_loans_still_has_estimated_forfait(self):
        data = inputs()
        data["old_loan"]["balance"] = data["new_loan"]["balance"] = 0
        result = calculate_tax(data)
        self.assertEqual(result["covered_months"], 1)
        self.assertEqual(result["first"]["gross_payment"], 0)
        self.assertEqual(result["first"]["net_payment"], 24.66)

    def test_editable_forfait_and_invalid_inputs(self):
        data = inputs()
        data["forfait_percent"] = 0
        self.assertEqual(calculate_tax(data)["first"]["forfait_tax"], 0)
        for key, value in (
            ("deduction_years", -1), ("deduction_years", 31),
            ("deduction_years", 2.5), ("deduction_years", True),
            ("woz_value", 0), ("woz_value", float("inf")),
            ("forfait_percent", -1), ("forfait_percent", 11),
            ("new_loan", {}), ("old_loan", None),
        ):
            data = inputs()
            data[key] = value
            with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                calculate_tax(data)


class TaxWebTests(unittest.TestCase):
    def setUp(self):
        self.client = app.test_client()

    def test_endpoint_and_shape(self):
        response = self.client.post("/api/tax", json=inputs())
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json["result"]["deduction_months"], 24)
        self.assertEqual(len(response.json["result"]["schedule"]), 120)

    def test_invalid_requests(self):
        for data in ([], {}, {"woz_value": 800000}):
            response = self.client.post("/api/tax", json=data)
            self.assertEqual(response.status_code, 400)
            self.assertIn("error", response.json)


if __name__ == "__main__":
    unittest.main()
