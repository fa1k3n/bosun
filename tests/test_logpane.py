"""The pane of a build's log (#59): its colours, escaped, run in node where it is installed; and what the script says of
the pane, read as text (CI has no browser)."""
import json
import subprocess
import unittest

from test_motion import NODE, function, read


class Text(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.js = read('app.js')

    def test_the_log_is_kept_by_the_patch_of_the_pane(self):
        # the pane is patched (morph) on each push; the log's own part is drawn by the log alone, so a live log is
        # never drawn again from nothing
        self.assertIn('data-own', function(self.js, 'morphNode'))
        self.assertIn('data-own', function(self.js, 'renderDetail'))
        self.assertNotIn('.innerHTML =', function(self.js, 'renderDetail'))

    def test_a_running_log_follows_over_its_own_stream_and_scrolls_unless_scrolled_up(self):
        live = function(self.js, 'followLog')
        self.assertIn("new EventSource('/api/log/'", live)
        self.assertIn('atEnd', live)
        self.assertIn('scrollTop', function(self.js, 'atEndOf'))

    def test_the_failure_first_then_the_sections_with_lines_search_and_the_raw_log(self):
        draw = function(self.js, 'drawLog')
        for text in ('Failure', '<details', 'lineHtml(', 'data-goto', 'data-log-search', '/raw', 'download'):
            self.assertIn(text, draw)
        line = function(self.js, 'lineHtml')
        self.assertIn('ansiHtml(', line)
        self.assertIn('data-line-link', line)


@unittest.skipUnless(NODE, 'node is not installed')
class Pure(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        js = read('app.js')
        cls.lib = '\n'.join([
            "const esc = (s) => String(s ?? '').replace(/[&<>\"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', "
            "'\"': '&quot;', \"'\": '&#39;' }[c]));",
            function(js, 'colour256'), function(js, 'sgr'), function(js, 'styleOf'), function(js, 'ansiHtml'),
            function(js, 'plainOf')])
        # the constant the colours are read from
        start = js.index('const ANSI = ')
        cls.lib = js[start:js.index(';\n', start) + 2] + cls.lib

    def run_js(self, expr):
        out = subprocess.run([NODE, '-e', self.lib + f'\nprocess.stdout.write(JSON.stringify({expr}));'],
                             capture_output=True, text=True, check=True)
        return json.loads(out.stdout)

    def test_text_is_escaped(self):
        self.assertEqual(self.run_js(r'ansiHtml("<script>alert(1)</script> & \"x\" \x27y\x27")'),
                         '&lt;script&gt;alert(1)&lt;/script&gt; &amp; &quot;x&quot; &#39;y&#39;')

    def test_colours_and_bold_become_spans_and_a_reset_ends_them(self):
        self.assertEqual(self.run_js(r'ansiHtml("\x1b[1m\x1b[31merror\x1b[0m: <x>")'),
                         '<span style="color:#f87171;font-weight:700">error</span>: &lt;x&gt;')
        self.assertEqual(self.run_js(r'ansiHtml("\x1b[32mok\x1b[39m plain \x1b[92mbright\x1b[m")'),
                         '<span style="color:#4ade80">ok</span> plain <span style="color:#86efac">bright</span>')
        self.assertEqual(self.run_js(r'ansiHtml("\x1b[38;5;208morange\x1b[0m \x1b[38;2;1;2;3mrgb\x1b[0m")'),
                         '<span style="color:#ff8700">orange</span> <span style="color:rgb(1,2,3)">rgb</span>')
        self.assertEqual(self.run_js(r'ansiHtml("\x1b[41;37mbg\x1b[0m")'),
                         '<span style="color:#e2e8f0;background:#f87171">bg</span>')

    def test_other_sequences_and_carriage_returns_are_left_out(self):
        self.assertEqual(self.run_js(r'ansiHtml("a\x1b[Kb\x1b]0;title\x07c")'), 'abc')
        self.assertEqual(self.run_js(r'ansiHtml("Building 1/9\rBuilding 9/9")'), 'Building 9/9')
        self.assertEqual(self.run_js(r'ansiHtml("\x1b[31m<b>\x1b[0m")'), '<span style="color:#f87171">&lt;b&gt;</span>')
        self.assertEqual(self.run_js(r'plainOf("\x1b[1m\x1b[31merror\x1b[0m: x\x1b[K\r")'), 'error: x')
        # a sequence cut short is text, escaped
        self.assertEqual(self.run_js(r'ansiHtml("\x1b[31")'), '\x1b[31')


if __name__ == '__main__':
    unittest.main()
