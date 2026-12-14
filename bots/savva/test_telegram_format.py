import html
from html.parser import HTMLParser
import unittest
import telegram_format as fmt


class Parsed(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True); self.stack=[]; self.text=[]
    def handle_starttag(self, tag, attrs): self.stack.append(tag)
    def handle_endtag(self, tag):
        assert self.stack.pop()==tag
    def handle_data(self, text): self.text.append(text)


class FormattingTests(unittest.TestCase):
    def test_screenshot_shapes(self):
        value=fmt.render('## Проверка\n### 1. Сон\n**Что верно:**\n- Книга *Why We Sleep*\n\n---\n')
        self.assertIn('<b>Проверка</b>',value)
        self.assertIn('<b>Что верно:</b>',value)
        self.assertIn('• Книга <i>Why We Sleep</i>',value)
        self.assertNotIn('###',value); self.assertNotIn('---',value)

    def test_code_and_untrusted_html_are_literal(self):
        value=fmt.render('```html\n<b>**literal**</b>\n```\n<script>x</script> & `a < b`')
        self.assertIn('&lt;b&gt;**literal**&lt;/b&gt;',value)
        self.assertNotIn('<script>',value)
        self.assertIn('<code>a &lt; b</code>',value)

    def test_links_escape_attributes_and_reject_script_scheme(self):
        value=fmt.render('[сайт](https://example.com/?a=1&b=2) [x](javascript:alert)')
        self.assertIn('href="https://example.com/?a=1&amp;b=2"',value)
        self.assertNotIn('href="javascript:',value)

    def test_long_nested_format_balanced_and_unicode_counted(self):
        source='## Заголовок\n**'+('строка 😀 & < > '*1500)+'**\n```\n'+('x < y\n'*900)+'```'
        all_text=[]
        for chunk in fmt.chunks(source):
            parsed=Parsed(); parsed.feed(chunk); parsed.close()
            self.assertEqual(parsed.stack,[])
            text=''.join(parsed.text)
            self.assertLessEqual(len(text.encode('utf-16-le'))//2,3500)
            all_text.append(text)
        expected=Parsed(); expected.feed(fmt.render(source))
        self.assertEqual(''.join(all_text),''.join(expected.text))

    def test_tiny_limit_and_unclosed_fence_do_not_lose_content(self):
        self.assertEqual(len(fmt.chunks('😀😀',2)),2)
        self.assertEqual(fmt.render('```\nhello'),'<pre>hello</pre>')

if __name__=='__main__': unittest.main()
