"""install.sh installs the files of web/ from a fixed list: each module and asset of the page must be on it, or it is not
installed (a module added to web/ and not to the list would be left out)."""
import os
import re
import unittest

from helpers import REPO, WEB

# what web/ holds that is not installed: the stylesheet's source and the script that compiles it
NOT_INSTALLED = {'input.css', 'build-css.sh'}


class InstallList(unittest.TestCase):
    def test_every_file_of_the_page_is_installed(self):
        with open(os.path.join(REPO, 'install.sh'), encoding='utf-8') as f:
            m = re.search(r'^for f in (.*?); do install -D -m 0644 "web/\$f"', f.read(), re.M)
        self.assertIsNotNone(m, 'no list of web/ files in install.sh')
        listed = set(m.group(1).split())
        files = {n for n in os.listdir(WEB) if os.path.isfile(os.path.join(WEB, n)) and not n.startswith('.')}
        self.assertEqual(sorted(files - listed - NOT_INSTALLED), [])
        self.assertEqual(sorted(listed - files), [])


if __name__ == '__main__':
    unittest.main()
