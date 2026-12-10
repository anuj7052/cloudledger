/* Split an email body into what was written and the quoted earlier mail below it. */
export function splitQuoted(body) {
  const lines = (body || '').replace(/\r/g, '').split('\n');
  const at = lines.findIndex((l, i) => /^\s*On .{4,200}wrote:\s*$/i.test(l) || /^\s*-{2,}\s*(Original|Forwarded) Message/i.test(l) || /^_{8,}\s*$/.test(l)
    || (/^\s*From:\s.+/i.test(l) && lines.slice(i + 1, i + 4).some(n => /^\s*(Sent|Date|To):\s/i.test(n))) || (/^\s*>/.test(l) && lines.slice(i).filter(n => n.trim()).every(n => /^\s*>/.test(n))));
  if (at <= 0) return [body || '', ''];
  return [lines.slice(0, at).join('\n').trimEnd(), lines.slice(at).join('\n').trim()];
}
