// Session credentials live in memory only. No credential URLs or browser storage.
export const MAX_TEXT = 262144;
export class ApiError extends Error {
  constructor(error, status = 0) {
    super(error?.message || 'The service could not complete this request.');
    this.code = error?.code || 'connection_unavailable';
    this.requirements = Array.isArray(error?.requirements) ? error.requirements : [];
    // Optional whitelisted worker refusal code (never worker text), e.g. 'approval_required'.
    // The shared tools report it inside details.
    const reason = error?.reason ?? error?.details?.reason;
    this.reason = typeof reason === 'string' ? reason : null;
    this.status = status;
    this.retryAfter = null; // seconds, from Retry-After on a throttled response
  }
}
export class GarageAPI {
  constructor(fetcher = globalThis.fetch.bind(globalThis)) { this.fetcher = fetcher; this.csrf = null; }
  async open(path, body, extraHeaders = {}) {
    try {
      return await this.fetcher(path, {method:body === undefined ? 'GET' : 'POST', credentials:'same-origin',
        cache:'no-store', headers:{'Content-Type':'application/json', ...(this.csrf ? {'X-CSRF-Token':this.csrf} : {}), ...extraHeaders},
        ...(body === undefined ? {} : {body:JSON.stringify(body)})});
    } catch { throw new ApiError({code:'connection_unavailable',message:'Cannot reach the private service.',requirements:['Check the SSH tunnel and dashboard service. No action is confirmed.']}); }
  }
  async unwrap(response) {
    let envelope;
    try { envelope = await response.json(); } catch { throw new ApiError({code:'invalid_response',message:'The service returned an unreadable response.'},response.status); }
    if (!response.ok || envelope.ok !== true) {
      const error = new ApiError(envelope.error,response.status), wait = Number(response.headers?.get?.('Retry-After'));
      if (Number.isInteger(wait) && wait > 0) error.retryAfter = wait;
      throw error;
    }
    return envelope.result;
  }
  async request(path, body, extraHeaders = {}) { return this.unwrap(await this.open(path,body,extraHeaders)); }
  async resume() { const result = await this.request('/api/session'); this.csrf = result.csrf; return result; }
  async login(token) { const result = await this.request('/api/login',{token}); this.csrf = result.csrf; return result; }
  async logout() { await this.request('/api/logout',{}); this.csrf = null; }
  status() { return this.request('/api/status'); }
  operation(operation, args = {}) { return this.request('/api/operations',{operation,args}); }
  // Sends one chat message and calls onEvent({type, ...}) for each live event. Resolves with the
  // updated conversation. A failed run rejects with an ApiError whose session is that conversation.
  async chat(args, onEvent = () => {}) {
    const response = await this.open('/api/chat/stream',args);
    if (response.status === 404) return this.operation('agent.run',args); // a server without streaming
    if (!response.headers?.get?.('Content-Type')?.includes('text/event-stream')) return this.unwrap(response);
    let session = null, failure = null;
    const parser = new EventParser(event => {
      if (event.type === 'done') session = event.session;
      else if (event.type === 'error') { failure = new ApiError(event.error,response.status); failure.session = event.session || null; }
      onEvent(event);
    });
    try {
      if (response.body?.getReader) {
        const reader = response.body.getReader(), decoder = new TextDecoder();
        for (let part = await reader.read(); !part.done; part = await reader.read()) parser.push(decoder.decode(part.value,{stream:true}));
      } else parser.push(await response.text());
    } catch { /* reported below unless the last event had arrived */ }
    if (failure) throw failure;
    if (session) return session;
    // The message was accepted, so it must not be sent again.
    throw new ApiError({code:'stream_interrupted',message:'The live connection ended early. The agent may still be working.'},response.status);
  }
}
// Server-sent events of our own server: "event:" and one "data:" JSON line per frame, ":" comments.
export class EventParser {
  constructor(onEvent) { this.onEvent = onEvent; this.buffer = ''; }
  push(text) {
    const frames = (this.buffer + text).split('\n\n');
    this.buffer = frames.pop();
    for (const frame of frames) {
      const field = name => frame.split('\n').find(line => line.startsWith(name))?.slice(name.length).trim();
      const type = field('event:'), data = field('data:');
      if (type && data) this.onEvent({...JSON.parse(data),type});
    }
  }
}
export function validateFile(file) {
  if (!file || file.size > MAX_TEXT) throw new ApiError({code:'file_limit',message:'Select a UTF-8 text file no larger than 256 KiB.'});
  if (!/^[\w .-]{1,120}$/.test(file.name) || ['.','..'].includes(file.name)) throw new ApiError({code:'filename',message:'Use a filename of at most 120 letters, numbers, spaces, dots, hyphens or underscores.'});
}
export async function readTextFile(file) {
  validateFile(file);
  let text;
  // ignoreBOM=true keeps U+FEFF in the decoded text, preserving source bytes
  // when the backend re-encodes UTF-8 for the original file and SHA256 provenance.
  try { text = new TextDecoder('utf-8',{fatal:true,ignoreBOM:true}).decode(await file.arrayBuffer()); }
  catch { throw new ApiError({code:'file_encoding',message:'Export the source as valid UTF-8 text.'}); }
  if (text.includes('\0') || text.split(/\r?\n/).filter(line => /^[+-]?(?:\d|\.\d)/.test(line.trim())).length > 20000)
    throw new ApiError({code:'file_limit',message:'Text must contain no binary bytes and at most 20,000 numeric rows.'});
  return text;
}
