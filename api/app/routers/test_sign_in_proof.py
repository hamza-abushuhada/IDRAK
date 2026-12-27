import unittest

from app.auth import proved_address


class ProvedAddress(unittest.TestCase):
    def test_only_the_mailbox_or_google_proves_whose_address_it_is(self):
        for method in ("oauth", "otp", "magiclink", "recovery"):
            self.assertTrue(proved_address({"amr": [{"method": method, "timestamp": 1}]}), method)
        self.assertTrue(proved_address({"amr": [{"method": "password"}, {"method": "otp"}]}))
        for claims in ({}, {"amr": None}, {"amr": []}, {"amr": [{"method": "password"}]}, {"amr": ["otp"]},
                       {"amr": [{"method": "token_refresh"}]}, {"amr": [{"method": "totp"}]}):
            self.assertFalse(proved_address(claims), claims)


if __name__ == "__main__":
    unittest.main()
