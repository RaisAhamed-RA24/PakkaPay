import unittest
from server import Stall

class T(unittest.TestCase):
    def setUp(self):
        self.now = 1_800_000_000
        self.s = Stall(":memory:", clock=lambda: self.now)
        self.s.beat = self.now
        self.s.register("9000000001", "1111", "A", "A", "a@examplebank")
        self.s.register("9000000002", "2222", "B", "B", "b@examplebank")
        self.ref = self.s.new_order(1, "tea")
    def status(self): return self.s.state(1)["orders"][0]["status"]
    def test_paid(self):
        self.assertEqual(self.s.bank_entry("a", self.ref, 15), "paid")
    def test_extra_is_not_paid(self):
        self.assertEqual(self.s.bank_entry("a", self.ref, 20), "wrong")
        self.assertEqual(self.status(), "wrong")
    def test_reuse(self):
        self.s.bank_entry("a", self.ref, 15)
        self.assertEqual(self.s.bank_entry("a", self.ref, 15), "duplicate transaction")
        self.assertEqual(self.s.bank_entry("b", self.ref, 15), "reference already used")
    def test_short_then_rest(self):
        self.assertEqual(self.s.bank_entry("a", self.ref, 1), "short")
        self.assertEqual(self.s.bank_entry("b", self.ref, 14), "paid")
    def test_late(self):
        self.now += 301
        self.assertEqual(self.s.bank_entry("a", self.ref, 15), "late")
    def test_not_found(self):
        self.now += 301; self.s.beat = self.now
        self.assertEqual(self.status(), "notfound")
    def test_offline_never_accuses(self):
        self.now += 301
        self.assertEqual(self.status(), "waiting")
    def test_delayed_feed_uses_bank_time(self):
        self.now += 400; self.s.beat = self.now; self.status()
        self.assertEqual(self.s.bank_entry("a", self.ref, 15, at=self.now - 300), "paid")
    def test_unknown_reference(self):
        self.assertEqual(self.s.bank_entry("a", "nope", 15), "unmatched")
        self.assertEqual(self.status(), "waiting")
    def test_stalls_are_separate(self):
        self.assertEqual(self.s.state(2)["orders"], [])
        self.s.claim(2, self.ref)
        self.assertEqual(self.s.state(1)["orders"][0]["claimed"], 0)
    def test_login_and_lockout(self):
        self.assertEqual(self.s.login("9000000001", "1111"), 1)
        for _ in range(5): self.assertIsNone(self.s.login("9000000001", "0000"))
        self.assertIsNone(self.s.login("9000000001", "1111"))
        self.now += 61
        self.assertEqual(self.s.login("9000000001", "1111"), 1)

if __name__ == "__main__": unittest.main()
