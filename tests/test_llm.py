"""kb.llm 的纯函数：围栏剥离（不调网络）。"""

import unittest

from kb.llm import strip_fence


class StripFenceTest(unittest.TestCase):
    def test_plain_json_untouched(self) -> None:
        self.assertEqual(strip_fence('{"a": 1}'), '{"a": 1}')

    def test_fenced_with_language_tag(self) -> None:
        text = '```json\n{"a": 1}\n```'
        self.assertEqual(strip_fence(text), '{"a": 1}')

    def test_fenced_without_tag(self) -> None:
        text = '```\n{"a": 1}\n```'
        self.assertEqual(strip_fence(text), '{"a": 1}')

    def test_surrounding_whitespace(self) -> None:
        self.assertEqual(strip_fence('  {"a": 1}  \n'), '{"a": 1}')


if __name__ == "__main__":
    unittest.main()
