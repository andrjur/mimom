"""Small dependency-free Markdown subset with balanced Telegram HTML chunks."""
import html
from html.parser import HTMLParser
import re


def inline(text):
    pattern = r'(`[^`\n]+`|\[([^]\n]+)\]\((https?://[^\s)]+)\)|\*\*(.+?)\*\*|__(.+?)__|~~(.+?)~~|(?<!\w)\*([^*\n]+)\*(?!\w))'
    result, offset = [], 0
    for m in re.finditer(pattern, text):
        result.append(html.escape(text[offset:m.start()]))
        value = m.group()
        if value.startswith('`'): rendered = '<code>'+html.escape(value[1:-1])+'</code>'
        elif m[2]: rendered = '<a href="'+html.escape(m[3], quote=True)+'">'+inline(m[2])+'</a>'
        else:
            tag = 'b' if m[4] or m[5] else 's' if m[6] else 'i'
            rendered = '<'+tag+'>'+inline(next(v for v in m.groups()[3:] if v is not None))+'</'+tag+'>'
        result.append(rendered); offset = m.end()
    result.append(html.escape(text[offset:]))
    return ''.join(result)


def render(markdown):
    lines, code = [], None
    for line in markdown.splitlines(keepends=True):
        if re.match(r'^\s*```', line):
            if code is None: code = []
            else:
                lines.append('<pre>'+html.escape(''.join(code))+'</pre>\n'); code = None
        elif code is not None: code.append(line)
        elif re.fullmatch(r'\s*(?:-{3,}|\*{3,}|_{3,})\s*', line): lines.append('\n')
        else:
            heading = re.match(r'^#{1,6}\s+(.+?)\s*#*\s*$', line)
            quote = re.match(r'^>\s?(.*)', line)
            if heading: lines.append('<b>'+inline(heading[1])+'</b>\n')
            elif quote: lines.append('<blockquote>'+inline(quote[1])+'</blockquote>\n')
            else: lines.append(inline(re.sub(r'^\s*[-*+]\s+', '• ', line)))
    if code is not None: lines.append('<pre>'+html.escape(''.join(code))+'</pre>')
    return ''.join(lines)


class Chunker(HTMLParser):
    def __init__(self, limit):
        super().__init__(convert_charrefs=True)
        self.limit, self.used, self.stack, self.buffer, self.chunks = limit, 0, [], [], []

    def flush(self):
        if not self.used: return
        self.chunks.append(''.join(self.buffer)+''.join('</'+tag+'>' for tag, _ in reversed(self.stack)))
        self.buffer = [opening for _, opening in self.stack]; self.used = 0

    def handle_starttag(self, tag, attrs):
        opening = '<'+tag+''.join(' '+key+'="'+html.escape(value, quote=True)+'"' for key, value in attrs)+'>'
        self.buffer.append(opening); self.stack.append((tag, opening))

    def handle_endtag(self, tag):
        self.buffer.append('</'+tag+'>'); self.stack.pop()

    def handle_data(self, text):
        while text:
            room = self.limit-self.used
            cut, units = 0, 0
            for char in text:
                size = 2 if ord(char)>0xffff else 1
                if units+size>room: break
                units += size; cut += 1
            if cut < len(text) and cut:
                boundary = max(text.rfind('\n', 0, cut), text.rfind(' ', 0, cut))
                if boundary > cut//2:
                    cut = boundary+1; units = len(text[:cut].encode('utf-16-le'))//2
            if not cut: self.flush(); continue
            self.buffer.append(html.escape(text[:cut])); self.used += units; text = text[cut:]
            if text: self.flush()


def chunks(markdown, limit=3500):
    if limit < 2: raise ValueError('Chunk limit must fit a Unicode character')
    parser = Chunker(limit)
    parser.feed(render(markdown)); parser.close(); parser.flush()
    return parser.chunks
