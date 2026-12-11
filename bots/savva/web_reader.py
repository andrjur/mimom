"""Bounded public-page reader. Requests are real, pinned to validated public IPs."""
import gzip
from html.parser import HTMLParser
import http.client
import ipaddress
import re
import socket
import ssl
import time
from urllib.parse import urljoin, urlsplit, urlunsplit

MAX_BYTES = 2 * 1024 * 1024
MAX_TEXT = 16000


def canonical(url):
    url = url.strip().rstrip('.,;!?')
    p = urlsplit(url)
    if p.hostname == 'htmlpreview.github.io' and p.query.startswith('https://raw.githubusercontent.com/'):
        return canonical(p.query)
    if p.scheme not in ('http', 'https') or not p.hostname or p.username or p.password:
        raise ValueError('unsupported_public_url')
    if p.port not in (None, 80, 443):
        raise ValueError('unsupported_port')
    return urlunsplit((p.scheme, p.netloc, p.path or '/', p.query, ''))


def urls(text):
    # Telegram text_link URLs are added by the caller as explicit source URLs.
    found = re.findall(r'https?://[^\s<>"\]\[)]+', text)
    result = []
    for value in found:
        try: value = canonical(value)
        except ValueError: continue
        if value not in result: result.append(value)
    return result[:3]


def public_addresses(host, port):
    addresses = list(dict.fromkeys(r[4][0] for r in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)))
    if not addresses or any(not ipaddress.ip_address(a).is_global for a in addresses):
        raise ValueError('non_public_address')
    return sorted(addresses,key=lambda address:':' in address)


class PinnedHTTPS(http.client.HTTPSConnection):
    def __init__(self, host, port, address, timeout):
        super().__init__(host, port, timeout=timeout, context=ssl.create_default_context())
        self.address = address

    def connect(self):
        sock = socket.create_connection((self.address, self.port), self.timeout)
        try: self.sock = self._context.wrap_socket(sock, server_hostname=self.host)
        except Exception:
            sock.close()
            raise


class PageText(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.hidden = []
        self.depth = 0
        self.article_depth = None
        self.main_depth = None
        self.text = []
        self.article = []
        self.main = []
        self.title = []
        self.in_title = False

    def handle_starttag(self, tag, attrs):
        void = tag in ('meta','link','img','br','hr','input','source','wbr','area','base','embed','param','track','col')
        if not void: self.depth += 1
        if tag in ('script','style','noscript','nav','header','footer','svg','form'):
            self.hidden.append((tag, self.depth))
        if tag == 'title': self.in_title = True
        if tag == 'article' and self.article_depth is None: self.article_depth = self.depth
        if tag == 'main' and self.main_depth is None: self.main_depth = self.depth
        if tag in ('p','h1','h2','h3','li','br','blockquote','div'):
            self.handle_data('\n')

    def handle_endtag(self, tag):
        if self.hidden and self.hidden[-1][0] == tag: self.hidden.pop()
        if tag == 'title': self.in_title = False
        if tag == 'article': self.article_depth = None
        if tag == 'main': self.main_depth = None
        self.depth = max(0, self.depth-1)

    def handle_data(self, data):
        if self.in_title: self.title.append(data)
        if self.hidden: return
        self.text.append(data)
        if self.article_depth is not None: self.article.append(data)
        if self.main_depth is not None: self.main.append(data)

    def result(self):
        selected = self.article if len(''.join(self.article)) > 120 else self.main
        if len(''.join(selected)) <= 120: selected = self.text
        text = re.sub(r'[ \t\r\f\v]+', ' ', ''.join(selected))
        text = re.sub(r'\n\s*\n+', '\n\n', text).strip()
        return ''.join(self.title).strip(), text


def fetch(url, timeout=12, resolver=public_addresses):
    started = time.monotonic()
    original = canonical(url)
    current = original
    for redirect in range(6):
        p = urlsplit(current)
        addresses = resolver(p.hostname, p.port or (443 if p.scheme == 'https' else 80))
        remaining = timeout-(time.monotonic()-started)
        if remaining <= 0: raise TimeoutError('web_deadline')
        if p.scheme == 'https':
            connection = PinnedHTTPS(p.hostname, p.port or 443, addresses[0], remaining)
        else:
            connection = http.client.HTTPConnection(addresses[0], p.port or 80, timeout=remaining)
        try:
            path = p.path + ('?'+p.query if p.query else '')
            connection.request('GET', path, headers={'Host':p.netloc,'User-Agent':'Savva/1.0 (public document reader)',
                                                    'Accept':'text/html,text/plain,application/json;q=0.8','Accept-Encoding':'identity'})
            response = connection.getresponse()
            status = response.status
            if status in (301,302,303,307,308):
                location = response.getheader('Location')
                if not location: raise ValueError('redirect_without_location')
                current = canonical(urljoin(current, location))
                continue
            if not 200 <= status < 300:
                return {'status':'http_error','http_status':status,'url':current,'text':'','title':''}
            raw = response.read(MAX_BYTES+1)
            if len(raw) > MAX_BYTES: raise ValueError('page_too_large')
            encoding = response.getheader('Content-Encoding','').lower()
            if encoding == 'gzip':
                import io
                with gzip.GzipFile(fileobj=io.BytesIO(raw)) as archive: raw = archive.read(MAX_BYTES+1)
                if len(raw) > MAX_BYTES: raise ValueError('page_too_large')
            kind = response.getheader('Content-Type','text/html').lower()
            if not any(k in kind for k in ('text/','application/json','application/xhtml')):
                return {'status':'unsupported_content','http_status':status,'url':current,'text':'','title':''}
            match = re.search(r'charset=["\']?([\w-]+)',kind)
            charset = match[1] if match else 'utf-8'
            try: body = raw.decode(charset,errors='replace')
            except LookupError: body = raw.decode('utf-8',errors='replace')
            if 'html' in kind or '<html' in body[:300].lower():
                parser = PageText(); parser.feed(body); title, text = parser.result()
            else: title, text = '', body
            status = 'ok' if len(text.strip()) >= 120 else 'insufficient_text'
            return {'status':status,'http_status':response.status,'url':current,'title':title[:250],
                    'text':text[:MAX_TEXT],'characters':len(text),'truncated':len(text)>MAX_TEXT,
                    'seconds':round(time.monotonic()-started,2),'method':'http_html'}
        finally: connection.close()
    raise ValueError('too_many_redirects')
