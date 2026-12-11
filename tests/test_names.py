"""No name is defined twice at the top of a module of web/ (#100): two pieces built apart once each added a
waits_now, and the second hid the first, which emptied the page."""
import ast
import os
import unittest

WEB = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'web')


class Names(unittest.TestCase):
    def test_no_top_level_name_is_defined_twice(self):
        for f in sorted(os.listdir(WEB)):
            if not f.endswith('.py'):
                continue
            with open(os.path.join(WEB, f), encoding='utf-8') as fh:
                tree = ast.parse(fh.read(), f)
            seen = {}
            for node in tree.body:
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    with self.subTest(module=f, name=node.name):
                        self.assertNotIn(node.name, seen, f'{f}: {node.name} at lines {seen.get(node.name)} and {node.lineno}')
                    seen[node.name] = node.lineno


if __name__ == '__main__':
    unittest.main()
