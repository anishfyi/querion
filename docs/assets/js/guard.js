// Querion's own check on a query (validate_sql in querion/safety.py), in the same order and with the same messages.
const edge = '[\\p{L}\\p{N}_]';
const words = 'insert|update|delete|drop|alter|truncate|grant|revoke|create|comment|copy|vacuum|analyze|reindex|cluster|listen|notify|do|call|merge|lock|set';
const forbidden = new RegExp(`(?<!${edge})(${words})(?!${edge})`, 'iu');
export function check(sql) {
  const q = (sql || '').trim();
  if (!q) return {why: 'empty query'};
  if (q.replace(/;+$/, '').includes(';')) return {why: 'multiple statements are not allowed'};
  const head = q.split(/\s+/)[0].toLowerCase();
  if (head !== 'select' && head !== 'with') return {why: `only SELECT/WITH queries are allowed (got '${head}')`};
  const m = forbidden.exec(q);
  if (m) return {why: 'query contains a forbidden (write/DDL) keyword', word: m[1], at: m.index};
  return {ok: true};
}
