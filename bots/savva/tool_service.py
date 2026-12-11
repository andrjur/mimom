"""Loopback-only local embeddings and sandboxed read-only Chromium rendering."""
import argparse
import gc
import hmac
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from pathlib import Path
import shutil
import sys
from urllib.parse import urlsplit
import knowledge
import web_reader


class Tools:
    def __init__(self, models):
        self.models = models
        self.model = None
        self.phase = 'idle'

    def embed(self, text):
        if self.model is None:
            from fastembed import TextEmbedding
            self.model = TextEmbedding(knowledge.MODEL,cache_dir=self.models,threads=2,local_files_only=True)
        vector = knowledge.unit(next(self.model.query_embed(text[:4000])))
        return {'model':knowledge.MODEL,'vector':vector}

    def passages(self,text,title):
        self.embed('проверка')
        from tokenizers import Tokenizer
        tokenizer=Tokenizer.from_str(self.model.model.tokenizer.to_str())
        tokenizer.no_truncation();tokenizer.no_padding()
        offsets=tokenizer.encode(text[:24000],add_special_tokens=False).offsets
        budget=max(16,116-len(tokenizer.encode(title[:60]+'\n').ids))
        rows=[];pos=0
        while pos<len(offsets):
            end=min(len(offsets),pos+budget)
            rows.append({'text':text[offsets[pos][0]:offsets[end-1][1]]})
            if end==len(offsets):break
            pos=max(pos+1,end-15)
        vectors=self.model.passage_embed([title[:60]+'\n'+r['text'] for r in rows],batch_size=16)
        for row,vector in zip(rows,vectors):row['vector']=knowledge.unit(vector)
        return {'model':knowledge.MODEL,'rows':rows}

    def render(self, url):
        # A browser is short lived. Do not retain both inference and Chromium RAM.
        self.model = None
        gc.collect()
        url = web_reader.canonical(url)
        p = urlsplit(url)
        addresses = web_reader.public_addresses(p.hostname,p.port or (443 if p.scheme=='https' else 80))
        address = addresses[0]
        if ':' in address:address = '['+address+']'
        self.phase='browser_binary'
        executable = shutil.which('chromium') or shutil.which('chromium-browser')
        if not executable:raise RuntimeError('chromium_not_installed')
        from playwright.sync_api import sync_playwright
        with sync_playwright() as pw:
            # Keep the Chromium sandbox enabled. Never use --no-sandbox.
            self.phase='sandbox_launch'
            browser = pw.chromium.launch(executable_path=executable,headless=True,chromium_sandbox=True,
                args=['--disable-gpu','--disable-dev-shm-usage','--host-resolver-rules=MAP '+p.hostname+' '+address+', MAP * ~NOTFOUND'])
            try:
                context = browser.new_context(service_workers='block',accept_downloads=False)
                count = [0]
                def route(request_route):
                    request = request_route.request
                    target = urlsplit(request.url)
                    count[0] += 1
                    # Restrict every request, not just the first document. Pin DNS above.
                    if (target.hostname != p.hostname or target.scheme not in ('http','https') or
                        target.port not in (None,80,443) or request.method not in ('GET','HEAD') or
                        request.resource_type in ('image','media','font','websocket') or count[0]>64):
                        request_route.abort()
                    else:request_route.continue_()
                context.route('**/*',route)
                context.route_web_socket('**/*',lambda socket:socket.close())
                page = context.new_page()
                self.phase='navigation'
                response = page.goto(url,wait_until='domcontentloaded',timeout=20000)
                try:page.wait_for_function('document.body && document.body.innerText.trim().length >= 120',timeout=7000)
                except Exception:pass
                title = page.title()
                article = page.locator('article, main').first
                text = article.inner_text(timeout=3000) if article.count() else page.locator('body').inner_text(timeout=3000)
                return {'status':'ok' if len(text)>=120 else 'insufficient_text','url':page.url,
                        'http_status':response.status if response else None,'title':title[:250],
                        'text':text[:web_reader.MAX_TEXT],'characters':len(text),
                        'truncated':len(text)>web_reader.MAX_TEXT,'method':'chromium_sandbox'}
            finally:browser.close()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--token-file',required=True)
    parser.add_argument('--models',required=True)
    parser.add_argument('--port',type=int,default=18761)
    parser.add_argument('--render-only',action='store_true')
    parser.add_argument('--embedding-only',action='store_true')
    args = parser.parse_args()
    token = Path(args.token_file).read_text().strip()
    if len(token)<32:raise SystemExit('tool token required')
    tools = Tools(args.models)
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*_):pass
        def do_POST(self):
            if not hmac.compare_digest(self.headers.get('Authorization',''),'Bearer '+token):
                self.send_error(403);return
            length = int(self.headers.get('Content-Length','0'))
            if not 0<length<=64000:self.send_error(413);return
            try:
                data = json.loads(self.rfile.read(length))
                if self.path=='/embed' and not args.render_only:result = tools.embed(str(data['text']))
                elif self.path=='/passages' and not args.render_only:result = tools.passages(str(data['text']),str(data.get('title','Савва')))
                elif self.path=='/render' and not args.embedding_only:result = tools.render(str(data['url']))
                else:self.send_error(404);return
                raw = json.dumps(result,ensure_ascii=True).encode()
                self.send_response(200)
            except Exception as error:
                # Names are sufficient for diagnosis; never expose keys/URLs in errors.
                raw = json.dumps({'status':'error','error_type':type(error).__name__,'phase':tools.phase}).encode()
                self.send_response(200)
            self.send_header('Content-Type','application/json');self.send_header('Content-Length',str(len(raw)))
            self.end_headers();self.wfile.write(raw)
    HTTPServer(('127.0.0.1',args.port),Handler).serve_forever()


if __name__=='__main__':main()
