import unittest

from notify import message


class TestNotify(unittest.TestCase):
    def test_message(self):
        self.assertEqual(message("fix typo"), {"text": "New pull request: fix typo"})


if __name__ == "__main__":
    unittest.main()
