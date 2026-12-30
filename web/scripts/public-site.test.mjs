import { test } from 'node:test';
import assert from 'node:assert/strict';
import { existsSync, readFileSync } from 'node:fs';
import marketing from '../src/i18n/messages/marketing.ts';
import { ARTICLES } from '../src/components/marketing/content/blog.ts';

const read = (p) => readFileSync(new URL(`../${p}`, import.meta.url), 'utf8');

/** Every sentence a visitor can read, with where it sits. */
function sentences(v, at = '') {
  if (typeof v === 'string') return [[at, v]];
  if (v && typeof v === 'object') return Object.entries(v).flatMap(([k, x]) => sentences(x, `${at}.${k}`));
  return [];
}
const all = [...sentences(marketing), ...sentences(ARTICLES, 'blog')];
const none = (pattern, why, list = all) => {
  const hits = list.filter(([, s]) => pattern.test(s)).map(([at, s]) => `${at}: ${s}`);
  assert.deepEqual(hits, [], why);
};

test('nothing sells a trial, a card payment or a waitlist that does not exist', () => {
  none(/14[- ]day(?:s)? (?:free|trial)|free trial|14 يوم (?:مجان|تجرب)|تجربة مجانية|تجربتك المجانية/i, 'no trial is enforced');
  none(/waitlist|قائمة الانتظار/i, 'sign-up is open');
  none(/downgrade|cancel any ?time|most popular|الأكثر اختيار/i, 'no paid plan is running');
});

test('the prices are the three proposals, and are labelled as proposals', () => {
  for (const l of ['ar', 'en']) {
    const c = marketing[l];
    assert.deepEqual(c.plans.items.map((p) => p.monthly), [19, 49, 99]);
    assert.match(c.pricing.badge, l === 'ar' ? /مقترحة/ : /proposed/i);
    assert.equal(String(c.pricing.nowPrice), '0');
    const rows = c.pricing.rows.map((r) => r.values);
    assert.deepEqual(rows.slice(0, 4), [['1', '3', '10'], ['1', '3', '10'], ['2', '8', '25'], ['10,000', '20,000', '60,000']]);
    assert.deepEqual(rows.at(-1), ['20', '300', '1,000']);
    assert.deepEqual(rows.find((r) => r[0] === false), [false, true, true]);
  }
});

test('no student numbers, placeholder phone or unread address are published', () => {
  none(/\b(?:19|20)\d{6,}\b/, 'student numbers stay private');
  none(/wa\.me|962790000000|hello@|@idrak\.online/i, 'only contacts that work');
});

test('no guarantee is given that the product cannot keep', () => {
  none(/100% (?:accurate|correct)|never counts? .*twice|every cashier system|works with (?:any|all) (?:POS|cashier)|always correct|كل أنظمة الكاشير|مستحيل تنحسب/i, 'no absolute promises');
});

test('visitors are spoken to in plain words', () => {
  none(/\b(?:API|OAuth|webhooks?|polling|endpoints?|deduplicat\w*)\b/i, 'technical words belong in the setup instructions');
});

test('every way of connecting is explained in full, in both languages', () => {
  const keys = ['loyverse', 'folder', 'woocommerce', 'website', 'whatsapp', 'files'];
  for (const l of ['ar', 'en']) {
    const m = marketing[l].connect.methods;
    assert.deepEqual(m.map((x) => x.key), keys);
    for (const x of m) for (const f of ['fit', 'how', 'gets', 'benefit', 'needs', 'limits', 'tested']) assert.ok(x[f]?.length, `${l} ${x.key} ${f}`);
    const store = m.find((x) => x.key === 'woocommerce');
    assert.match(store.limits.join(' '), l === 'ar' ? /زبائن المتجر/ : /customers aren't added/, 'the missing customers are stated');
  }
});

test('Arabic and English say the same things in the same places', () => {
  const shape = (v) => sentences(v).map(([at]) => at);
  assert.deepEqual(shape(marketing.ar), shape(marketing.en));
});

test('the free check states the limits the server applies', () => {
  const api = read('../api/app/routers/public.py');
  const ui = read('src/components/marketing/HealthCheck.tsx');
  assert.match(api, /CHECK_BYTES = 2 \* 1024 \* 1024/);
  assert.match(ui, /MAX_BYTES = 2 \* 1024 \* 1024/);
  for (const l of ['ar', 'en']) assert.match(marketing[l].health.drop.hint, /2.*1,000/);
});

test('the live demo is not promoted on the public pages', () => {
  none(/live demo|demo account|العرض الحي|حساب تجريبي/i, 'the demo is retired');
});

test('nobody can sign in to, or join, a shared demo shop', () => {
  for (const p of ['src/app/[locale]/(auth)/login/page.tsx', 'src/app/[locale]/onboarding/page.tsx', '../api/app/routers/me.py', '../api/seed/seed.py'])
    assert.doesNotMatch(read(p), /@nashama|@alshifa|Idrak@Demo|DEMO_|join-demo/i, p);
});

test('every product picture exists in both languages and both sizes', () => {
  for (const s of ['dashboard', 'products', 'insights', 'report', 'connect'])
    for (const l of ['ar', 'en']) for (const m of ['', '-m']) assert.ok(existsSync(new URL(`../public/product/${s}-${l}${m}.webp`, import.meta.url)), `${s}-${l}${m}`);
});
