import unittest

from triage import label


class TestTriage(unittest.TestCase):
    def test_label(self):
        self.assertEqual(label(" Bug "), "bug")
        self.assertEqual(label("no idea"), "other")


if __name__ == "__main__":
    unittest.main()
