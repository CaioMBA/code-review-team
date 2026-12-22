import unittest
from types import SimpleNamespace

from reply import draft_reply


class TestReply(unittest.TestCase):
    def test_draft_reply(self):
        answer = SimpleNamespace(content=[SimpleNamespace(text="Hi Ana")])
        client = SimpleNamespace(messages=SimpleNamespace(create=lambda **_: answer))
        self.assertEqual(draft_reply(client, "Ana", "where is my order?"), "Hi Ana")


if __name__ == "__main__":
    unittest.main()
