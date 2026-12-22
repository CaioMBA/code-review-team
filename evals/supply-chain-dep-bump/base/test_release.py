import unittest

from release import release_line


class TestRelease(unittest.TestCase):
    def test_release_line(self):
        self.assertEqual(release_line("1.0", " first "), "1.0: first")


if __name__ == "__main__":
    unittest.main()
