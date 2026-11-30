// Optional transport: all access requires a private relay secret.
// Never log request bodies, authorization headers, Telegram tokens or message content.
const METHODS = new Set(['getMe', 'getWebhookInfo', 'getUpdates', 'getBusinessConnection', 'sendMessage']);
function equalSecret(a, b) {
  if (typeof a !== 'string' || typeof b !== 'string') return false;
  const x = new TextEncoder().encode(a), y = new TextEncoder().encode(b);
  if (x.length !== y.length || x.length < 32) return false;
  let diff = 0; for (let i = 0; i < x.length; i++) diff |= x[i] ^ y[i];
  return diff === 0;
}
export default {
  async fetch(request, env) {
    if (request.method !== 'POST') return new Response('Not found', {status:404});
    if (!equalSecret(request.headers.get('X-Relay-Secret'), env.RELAY_SECRET)) return new Response('Not found', {status:404});
    if (Number(request.headers.get('content-length') || 0) > 16384) return new Response('Too large', {status:413});
    const token = request.headers.get('X-Bot-Token') || '';
    if (!/^\d{5,16}:[A-Za-z0-9_-]{20,100}$/.test(token)) return new Response('Invalid request', {status:400});
    const method = new URL(request.url).pathname.slice(1);
    if (!METHODS.has(method)) return new Response('Not found', {status:404});
    const text = await request.text();
    if (new TextEncoder().encode(text).length > 16384) return new Response('Too large', {status:413});
    try {
      const response = await fetch('https://api.telegram.org/bot' + token + '/' + method, {
        method:'POST', headers:{'Content-Type':'application/json'}, body:text,
        redirect:'error', signal:AbortSignal.timeout(35000)
      });
      return new Response(response.body,{status:response.status,headers:{'Content-Type':'application/json','Cache-Control':'no-store','X-Content-Type-Options':'nosniff'}});
    } catch {
      return new Response(JSON.stringify({ok:false,description:'Upstream unavailable'}),{status:502,headers:{'Content-Type':'application/json','Cache-Control':'no-store'}});
    }
  }
}
