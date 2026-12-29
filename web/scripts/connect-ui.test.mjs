import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

const read = (p) => readFileSync(new URL(`../src/${p}`, import.meta.url), 'utf8');
const code = (s) => s.replace(/\/\*[\s\S]*?\*\//g, '').replace(/^\s*\/\/.*$/gm, '');
const vendors = read('components/app/connect/vendors.tsx');
const wizard = read('components/app/connect/ConnectWizard.tsx');
const page = ['workspace/data/ConnectTab.tsx', 'app/connect/system.ts', 'app/connect/SystemCard.tsx', 'app/connect/ManageSystem.tsx']
  .map((f) => read(`components/${f}`)).join('\n');
const review = read('app/[locale]/app/integrations/review/page.tsx');
const model = read('components/app/connect/model.ts');

test('a passed test on a stopped connection says it still has to be connected again', () => {
  assert.match(code(page), /t === true && conn\.status_detail\?\.state === "needs_reconnection"[\s\S]{0,200}Connect it again below/);
});

test('stock whose cost is unknown is never shown as worth nothing', () => {
  const inventory = code(read('components/workspace/products/ProductsTab.tsx'));
  const value = inventory.slice(inventory.indexOf('key: "value"'), inventory.indexOf('key: "sold30"'));
  assert.match(value, /cost_known === false \? [\s\S]{0,80}tx\("no cost"/);
  assert.match(inventory, /with no cost, left out/);
});

test('a report is taken away through Export alone, in all three formats', () => {
  const menu = code(read('components/reports/ExportMenu.tsx'));
  assert.match(menu, /tx\("Export", "تصدير"\)/);
  for (const format of ['pdf', 'xlsx', 'csv']) assert.match(menu, new RegExp(`go\\("${format}"\\)`));
  for (const file of ['components/reports/ExportMenu.tsx', 'components/reports/ReportScreen.tsx',
    'components/reports/SendReport.tsx', 'components/reports/ReportView.tsx', 'components/reports/CatalogGrid.tsx', 'app/[locale]/app/reports/page.tsx']) {
    assert.doesNotMatch(code(read(file)), /window\.print|Printer|tx\("Print"/, `${file} prints by itself`);
  }
});

test('a shop with nothing uploaded is never told it has no leaks', () => {
  const source = code(read('components/workspace/insights/LeaksTab.tsx'));
  const asked = source.search(/checked === false \? \([\s\S]{0,120}Nothing to check yet/);
  assert.ok(asked > 0 && asked < source.search(/We check again every few minutes/), 'an empty shop is called clean');
});

test('goals are changed only from a manager\'s dashboard, and uploaded files are not opened to a cashier', () => {
  const buttons = read('components/home/Dashboard.tsx').split('\n').filter((l) => l.includes('setEditing(true)'));
  assert.equal(buttons.length, 2);
  for (const l of buttons) assert.match(l, /action=\{can\("manager"\) && </);
  assert.match(read('app/[locale]/app/data/layout.tsx'), /<RoleGate min="accountant">/);
});

test('a cashier\'s menu is AI, dashboard, sales, products, customers, notifications and settings', () => {
  const items = [...read('components/app/AppShell.tsx').matchAll(/\{ href: "([^"]+)", en: [^}]*\}/g)];
  const open = items.filter((m) => !/min: "(accountant|manager|owner)"/.test(m[0])).map((m) => m[1]);
  assert.deepEqual(open, ['/app', '/app/dashboard', '/app/sales', '/app/products', '/app/customers', '/app/notifications', '/app/settings']);
  assert.equal(items.length, 12);
});

test('a closed screen stays closed when its address is typed', () => {
  for (const area of ['reorder', 'suppliers', 'insights', 'reports', 'data', 'integrations']) {
    assert.match(read(`app/[locale]/app/${area}/layout.tsx`), /<RoleGate min="accountant">\{children\}<\/RoleGate>/, area);
  }
  assert.match(read('app/[locale]/app/settings/layout.tsx'), /own \? <>\{children\}<\/> : <RoleGate min="accountant">\{children\}<\/RoleGate>/);
  const settings = code(read('app/[locale]/app/settings/page.tsx'));
  const forAll = settings.slice(settings.indexOf('export default function SettingsPage'), settings.indexOf('function BusinessSettings'));
  assert.match(forAll, /if \(can\("accountant"\)\) return <BusinessSettings \/>;/);
  assert.doesNotMatch(forAll.slice(forAll.indexOf('BusinessSettings />')), /SettingsNav|BranchesCard|DangerCard|BusinessForm|useApiQuery/);
  const notes = code(read('app/[locale]/app/notifications/page.tsx'));
  assert.match(notes, /value: "rules"[^}]*min: "accountant"/);
  assert.match(notes, /TABS\.filter\(\(t\) => finance \|\| !\("min" in t\)\)/);
  const sales = code(read('app/[locale]/app/sales/page.tsx'));
  assert.match(sales, /value: "whatsapp"[^}]*min: "accountant"/);
  assert.match(sales, /TABS\.filter\(\(t\) => finance \|\| !\("min" in t\)\)/);
  assert.match(sales, /<PageTabs [^>]*tabs=\{tabs\}/);
});

test('no cost, profit or margin is drawn for a cashier', () => {
  const dash = code(read('components/home/Dashboard.tsx'));
  assert.match(dash, /\{finance && <Stat id="kpi-profit"/);
  assert.match(dash, /\{!finance \? \([\s\S]{0,400}\) : <Stat id="kpi-margin"/);
  assert.match(dash, /<SalesTrendChart series=\{d\.series\} profit=\{finance\}/);
  assert.match(dash, /!finance \? \[\] : \[\{ key: "margin"/);
  assert.match(dash, /can\("accountant"\) && <Link href=\{`\/\$\{locale\}\/app\/insights\?tab=branches/);
  const list = code(read('components/workspace/products/ProductsTab.tsx'));
  assert.match(list, /!finance \? \{ key: "price", label: tx\("Price", "السعر"\)/);
  assert.match(list, /!finance \? \[\] : \[\{\s*key: "margin"/);
  assert.match(list, /finance \|\| f\.v !== "below_cost"/);
  assert.match(list, /!finance \? \[\] : \[\{\s*key: "value"/);
  assert.match(list, /\{finance && \(\s*<div[^>]*>\s*\{shelf \? \(\s*<>\s*<Stat tone="terra" label=\{tx\("Stock value at cost"/);
  const one = code(read('app/[locale]/app/products/[id]/page.tsx'));
  for (const part of ['<div data-basira="cost-field">', '<Section id="product-forecast"',
    '<Stat label={tx("Margin"', '<Stat label={tx("Expected next 30 days"', '<Section className="lg:col-span-2" title={tx("Names Idrak has learned"']) {
    assert.ok(one.includes(`{finance && ${part}`), part);
  }
  assert.match(one, /!finance \? \[\] : \[\{ name: tx\("Unit cost"/);
  assert.match(code(read('app/[locale]/app/sales/page.tsx')), /can\("accountant"\) && <KV k=\{s\.status === "returned" \? tx\("Profit given back/);
});

test('IDRAK AI offers a cashier only what it will answer', () => {
  const chat = code(read('components/assistant/Composer.tsx'));
  const commands = [...chat.matchAll(/\{ cmd: "\/(\w+) ?"[^}]*\}/g)];
  assert.deepEqual(commands.filter((m) => !m[0].includes('min: "accountant"')).map((m) => m[1]), ['goto', 'help']);
  assert.match(chat, /COMMANDS\.filter\(\(c\) => \(!c\.min \|\| can\(c\.min\)\)/);
  assert.doesNotMatch(chat, /SUGGESTIONS/);
});

test('the Team page names every area a cashier has, in both languages', () => {
  const role = read('components/workspace/common.tsx').split('\n').find((l) => l.includes('v: "cashier"'));
  for (const words of [/Dashboard, sales, products & stock, and customers/, /Read only, without costs or profit/,
    /لوحة التحكم والمبيعات والأصناف والمخزون والزبائن/, /بلا تكاليف ولا أرباح/]) assert.match(role, words);
});

test('changing business or role starts every screen again, so no figure is carried across', () => {
  const mains = code(read('components/app/AppShell.tsx')).match(/<main\b[^>]*>/g);
  assert.ok(mains?.length);
  for (const main of mains) assert.match(main, /key=\{`\$\{org\.id\}:\$\{org\.role\}`\}/);
});

test('exactly two platforms are offered, one per type', () => {
  const codes = [...vendors.matchAll(/code: "([a-z_]+)"/g)].map((m) => m[1]);
  assert.deepEqual(codes, ['loyverse', 'woocommerce']);
  assert.match(vendors, /kind: "pos"/);
  assert.match(vendors, /kind: "store"/);
});

test('no coming-soon or unbuilt platform card survives in the client path', () => {
  for (const source of [vendors, wizard, page].map(code)) {
    assert.doesNotMatch(source, /ComingSoon|coming soon|قريبًا/i);
  }
  for (const gone of ['foodics', 'odoo', 'lightspeed', 'shopify', 'salla', 'zid']) {
    assert.doesNotMatch(code(vendors + wizard), new RegExp(gone, 'i'), `${gone} is back`);
  }
});

test('the Lab and the API-key store are internal tooling, not a merchant choice', () => {
  assert.match(wizard, /internalTools\(me\)/);
  assert.match(wizard, /lab: labAvailable/);
  assert.match(wizard, /const labAvailable = internal &&/);
  assert.match(wizard, /storekey: internal &&/);
});

test('an address anyone can type opens no support tool', () => {
  assert.match(code(model), /internalTools = \(me[\s\S]{0,120}me\?\.is_super_admin === true\s*&&[\s\S]{0,120}"internal"/);
  for (const source of [wizard, page].map(code)) assert.doesNotMatch(source, /internal(Tools|Param)\(\)/);
});

test('the wider WooCommerce permission is explained before it is asked for, and can be declined', () => {
  const woo = code(wizard).slice(code(wizard).indexOf('id="w-woo"'), code(wizard).indexOf('id="w-storekey"'));
  assert.match(woo, /will ask for “read and write”/);
  assert.match(woo, /never changes your orders, products, prices or stock/);
  assert.match(woo, /Reading only/);
  assert.match(code(wizard), /\/integrations\/woocommerce\/begin[\s\S]{0,160}\binstant\b/);
});

test('a shop that approved reading only is offered instant updates, never moved to them', () => {
  assert.match(code(page), /instant === "off"[\s\S]{0,1400}onReconnect\("woocommerce"\)[\s\S]{0,200}Turn on instant updates/);
  assert.match(code(page), /instant === "problem"[\s\S]{0,300}reads it on a schedule/);
});

test('type is still chosen before platform, over four phases', () => {
  assert.match(wizard, /step === "type"/);
  assert.match(wizard, /step === "provider"/);
  assert.match(model, /PHASES = 4/);
});

test('connecting another system is always offered: a till, a shop or WhatsApp', () => {
  assert.match(code(page), /\{canManage && \([\s\S]{0,300}<ConnectChoices /);
  const choices = code(read('components/app/connect/ConnectChoices.tsx'));
  for (const kind of ['pos', 'store', 'whatsapp']) assert.match(choices, new RegExp(`k: "${kind}" as const`));
});

test('each screen keeps its filters behind one button', () => {
  for (const file of ['app/[locale]/app/sales/page.tsx', 'components/workspace/products/ProductsTab.tsx', 'components/workspace/products/ReorderTab.tsx',
    'components/workspace/customers/CustomersList.tsx', 'components/workspace/insights/ForecastTab.tsx', 'components/workspace/operations/EmployeesTab.tsx',
    'components/workspace/sales/OrdersTab.tsx', 'components/home/Dashboard.tsx', 'components/reports/Filters.tsx', 'app/[locale]/app/settings/audit/page.tsx']) {
    const source = code(read(file));
    assert.match(source, /<ScreenFilters /, file);
    assert.doesNotMatch(source, /<Select\b|<Chip\b/, `${file} has a filter outside the dialog`);
  }
});

test('an empty WhatsApp list says when messages were put aside', () => {
  assert.match(code(read('components/workspace/sales/OrdersTab.tsx')), /\{aside > 0 && <Button [^\n]*order_status: "ignored"/);
});

test('an order sent by WhatsApp keeps its message after its supplier leaves the list', () => {
  const source = code(read('components/workspace/products/ReorderTab.tsx'));
  const screen = source.slice(source.indexOf('function ReorderScreen'), source.indexOf('function Groups'));
  assert.match(screen, /useState<POResult\["purchase_orders"\] \| null>/);
  assert.match(screen, /<Modal open=\{!!messages\}/);
});

test('a WhatsApp link always carries the number with its country, or none', async () => {
  const { waNumber, waLink } = await import('../src/lib/whatsapp.ts');
  for (const raw of ['0791234567', '+962 79 123 4567', '00962791234567', '962 0791234567', '٠٧٩١٢٣٤٥٦٧', '791234567']) assert.equal(waNumber(raw), '962791234567', raw);
  assert.equal(waNumber('+971501234567'), '971501234567');
  for (const bad of [null, '', '12', '079123', '0212345678']) assert.equal(waNumber(bad), '', String(bad));
  assert.equal(waLink('a & b\nج', '0791234567'), 'https://wa.me/962791234567?text=a%20%26%20b%0A%D8%AC');
});

test('every merchant-facing string ships in both languages', () => {
  for (const [name, source] of [['wizard', wizard], ['page', page], ['review', review]]) {
    const calls = [...source.matchAll(/\btx\(\s*(`[^`]*`|"(?:[^"\\]|\\.)*")\s*,/g)];
    assert.ok(calls.length > 10, `${name}: no bilingual strings found`);
    for (const call of calls) {
      const after = source.slice(call.index + call[0].length, call.index + call[0].length + 400);
      assert.match(after, /^\s*(`|")/, `${name}: a string with no Arabic beside it: ${call[1].slice(0, 60)}`);
    }
  }
});

test('the states are the ones the plan approved, and nothing more', () => {
  const states = [...page.matchAll(/^\s{2}(\w+): \{ tone:/gm)].map((m) => m[1]);
  assert.deepEqual(new Set(states),
    new Set(['connected', 'syncing', 'update_delayed', 'needs_review', 'needs_reconnection', 'disconnected']));
});

test('no screen invents a synchronisation percentage', () => {
  for (const source of [wizard, page, review].map(code)) {
    assert.doesNotMatch(source, /progress\s*[%=]|percent|\bETA\b/i);
  }
});

test('unavailable data is said plainly and never shown as a zero', () => {
  assert.match(page, /not available from this system|غير متاح من هذا النظام/);
  assert.match(page, /doesn't say what your goods cost, profit on those sales is shown as incomplete/);
});

test('a state that asks for something offers the action that answers it', () => {
  assert.match(page, /needs_reconnection[\s\S]{0,400}onReconnect\("loyverse"\)/);
  assert.match(page, /needs_reconnection[\s\S]{0,400}onReconnect\("woocommerce"\)/);
  assert.match(page, /needs_reconsent[\s\S]{0,400}extra permissions/);
});

test('no credential or secret is read into a screen', () => {
  for (const source of [wizard, page, review].map(code)) {
    assert.doesNotMatch(source, /webhook_secret|access_token|refresh_token|\.secret\b/);
  }
});

test('the review screen speaks to a shopkeeper, not to an engineer', () => {
  for (const term of ['fingerprint', 'idempot', 'RLS', 'lease', 'org_id', 'pos_conflicts']) {
    assert.doesNotMatch(code(review), new RegExp(term, 'i'), `the review screen says "${term}"`);
  }
});

test('an unmapped store is asked the one question that resolves it', () => {
  assert.match(code(review), /STORE_REASONS = new Set\(\["unmapped_store"/);
  assert.match(code(review), /STORE_REASONS\.has\(q\.reason\)[\s\S]{0,1200}Choose the branch/);
  assert.match(code(review), /connections\/\$\{g\.first\.connection_id\}\/stores/);
  assert.match(code(review), /branches\.map\(/);
});

test('an unrecognised item is answered with a product, a new one, or left out', () => {
  assert.match(code(review), /conflicts\/\$\{g\.first\.id\}\/product/);
  assert.match(code(review), /Add as a new product/);
  assert.match(code(review), /Leave it out/);
  assert.doesNotMatch(code(review), /\{[^}]*(external_id|reference_id|event_type)\}\s*</);
});

test('linking a store does not claim the sales have already arrived', () => {
  assert.match(code(review), /comes in by itself in a moment/);
  assert.doesNotMatch(code(review), /sales imported|تم استيراد/i);
});

test('sales arrive by themselves, so no merchant is offered Sync now', () => {
  assert.equal((code(page).match(/tx\("Sync now"/g) || []).length, 2);
  assert.equal((code(page).match(/\(internalTools\(me\) \|\| !autoSync\) && \(?\s*<Button size="sm"/g) || []).length, 2);
});

test('a plan that shares only recent sales says from which day', () => {
  assert.match(code(page), /conn\.history_from && [\s\S]{0,260}For older sales, upload a file/);
});

test('an invoice shows its amounts to the fils, never rounded', () => {
  const sales = code(read('app/[locale]/app/sales/page.tsx'));
  assert.ok(sales.includes('<Money decimals={3}'));
  assert.doesNotMatch(sales, /<Money (?!decimals=\{3\})/);
});

test('a system read on a schedule says how often, not "every few minutes"', () => {
  assert.doesNotMatch(code(page), /every few minutes/);
  assert.match(code(page), /about every 15 minutes/);
});

test('a system that cannot sync never says its updates arrive', async () => {
  const { updatesBy } = await import(new URL('../src/components/app/connect/model.ts', import.meta.url));
  const conn = (state, updates_by, status = 'connected') => ({ status, last_success_at: 'x', status_detail: { state, updates_by } });
  assert.equal(updatesBy([conn('needs_reconnection', 'webhook')]), 'paused');
  assert.equal(updatesBy([conn('needs_reconnection', 'polling', 'error')]), 'paused');
  assert.equal(updatesBy([{ status: 'error', last_error: 'reconnect_required', last_success_at: 'x' }]), 'paused');
  assert.equal(updatesBy([conn('disconnected', 'manual', 'disconnected')]), 'off');
  const oneMorePermission = conn('needs_reconnection', 'webhook');
  oneMorePermission.status_detail.needs_reconsent = true;
  assert.equal(updatesBy([oneMorePermission]), 'webhook');
  assert.equal(updatesBy([{ ...oneMorePermission, last_error: 'reconnect_required' }]), 'paused');
  assert.match(code(page), /conns\.some\(stoppedUntilReconnected\)[\s\S]{0,600}Your sales keep arriving meanwhile/);
  assert.equal(updatesBy([conn('connected', 'webhook')]), 'webhook');
  assert.equal(updatesBy([conn('connected', 'polling')]), 'polling');
  assert.equal(updatesBy([conn('connected', 'manual')]), 'manual');
  assert.equal(updatesBy([conn('needs_reconnection', 'webhook'), conn('connected', 'polling')]), 'polling');
  assert.equal(updatesBy([conn('disconnected', 'manual', 'disconnected'), conn('connected', 'webhook')]), 'webhook');
  assert.match(code(page), /updates === "off"[\s\S]{0,120}updates === "paused"[\s\S]{0,220}Updates arrive on their own/);
  assert.match(code(page), /updates === "paused"[\s\S]{0,320}autoSync \? tx\("New sales, refunds/);
});

test('an owner comes back from Loyverse in the language they started in', async () => {
  const store = new Map();
  globalThis.sessionStorage = { getItem: (k) => store.get(k) ?? null, setItem: (k, v) => store.set(k, v), removeItem: (k) => store.delete(k) };
  try {
    const { returnInOwnLanguage, savePending, takePending } = await import(new URL('../src/components/app/connect/pending.ts', import.meta.url));
    const back = { pathname: '/ar/app/integrations/loyverse/callback', search: '?code=a%2Bb&state=s', hash: '#x' };
    const started = (locale) => savePending({ intent: 'i', state: 's', org: 'o', user: 'u', expires_at: Date.now() / 1000 + 600, locale }, 'loyverse');

    started('en');
    assert.equal(returnInOwnLanguage('loyverse', 'ar', back), '/en/app/integrations/loyverse/callback?code=a%2Bb&state=s#x');
    assert.equal(returnInOwnLanguage('loyverse', 'en', { ...back, pathname: '/en/app/integrations/loyverse/callback' }), null);
    assert.equal(takePending('loyverse').state, 's');
    assert.equal(takePending('loyverse'), null);

    started('ar');
    assert.equal(returnInOwnLanguage('loyverse', 'ar', back), null);
    for (const odd of [undefined, '/evil.example', 'fr', 7]) {
      started(odd);
      assert.equal(returnInOwnLanguage('loyverse', 'ar', back), null);
    }
    store.clear();
    assert.equal(returnInOwnLanguage('loyverse', 'ar', back), null);
  } finally { delete globalThis.sessionStorage; }
  const callback = code(readFileSync(new URL('../src/app/[locale]/app/integrations/loyverse/callback/page.tsx', import.meta.url), 'utf8'));
  assert.ok(callback.indexOf('returnInOwnLanguage("loyverse"') < callback.indexOf('takePending("loyverse")'));
  assert.match(code(wizard), /locale: tx\.locale \}, "loyverse"\)/);
});

test('in an Arabic line a minus stays in front of its number', async () => {
  const f = await import('../src/lib/format.ts');
  assert.equal(f.pct(-86.6), '\u2066−86.6%\u2069');
  assert.equal(f.num(-3), '\u2066-3\u2069');
  assert.equal(f.jd(-0.007, 'ar'), '\u2066-0.007\u2069 د.أ');
  assert.equal(f.signed('+JD 12'), '\u2066+JD 12\u2069');
  assert.equal(f.jd(-0.007, 'en'), 'JD -0.007');
  assert.equal(f.pct(12.5), '12.5%');
  assert.equal(f.num(1240), '1,240');
  assert.match(code(read('components/reports/ReportView.tsx')), /isolateDates\(pick\(section\.note, locale\)\)/);
});

const box = (o = {}) => { const m = new Map(Object.entries(o)); return { getItem: (k) => m.get(k) ?? null, setItem: (k, v) => m.set(k, v), removeItem: (k) => m.delete(k) }; };

test('choosing another business in one tab does not move the other tabs', async () => {
  const { orgOfTab, keepOrg } = await import('../src/lib/tab.ts');
  const browser = box({ basira_org: 'A' }), one = box(), two = box();
  assert.equal(orgOfTab(one, browser), 'A');
  assert.equal(orgOfTab(two, browser), 'A');
  keepOrg('B', two, browser);
  assert.equal(orgOfTab(two, browser), 'B');
  assert.equal(orgOfTab(one, browser), 'A');
  assert.equal(orgOfTab(box(), browser), 'B');
  keepOrg(null, two, browser);
  assert.equal(orgOfTab(two, browser), null);
  assert.equal(orgOfTab(one, browser), 'A');
});

test('a tab never asks the server as another account than the one it shows', async () => {
  const { holdTab, releaseTab, stillOurs, wasDenied } = await import('../src/lib/tab.ts');
  const left = []; let denied = 0;
  assert.equal(stillOurs('anybody'), true);
  assert.equal(holdTab('owner', () => left.push('left'), () => denied++), false);
  assert.equal(stillOurs('owner'), true);
  wasDenied();
  assert.equal(stillOurs('cashier'), false);
  assert.equal(stillOurs('cashier'), false);
  wasDenied();
  assert.deepEqual(left, ['left']);
  assert.equal(denied, 1);
  releaseTab();
  assert.equal(stillOurs(null), true);
  assert.equal(holdTab('cashier', () => left.push('left'), () => {}), true);
  assert.equal(stillOurs(null), false);
  assert.deepEqual(left, ['left', 'left']);
  releaseTab();
});

test('an invitation leads an account back to itself, and nowhere outside the site', async () => {
  const { localPath, inviteIn, inviteState, sameEmail } = await import('../src/lib/invite.ts');
  const token = 'AbcDef-123_example-token';
  assert.equal(localPath(`/en/invite/${token}`), `/en/invite/${token}`);
  assert.equal(localPath('/ar/app?a=1#b'), '/ar/app?a=1#b');
  for (const bad of [null, '', 'https://evil.example/en', '//evil.example', '/\\evil.example', '/\t/evil.example', '/.//evil.example', 'javascript:alert(1)'])
    assert.equal(localPath(bad), null, String(bad));
  assert.equal(inviteIn(`/en/invite/${token}`), token);
  for (const other of [null, '/en/app', `/en/invite/${token}/x`, `/en/invite/${token}?x=1`, '/en/invite/short', '/en/invite/..%2F..%2Fapp-somewhere'])
    assert.equal(inviteIn(other), null, String(other));
  const later = '2027-01-01T00:00:00Z', now = Date.parse('2026-12-25T00:00:00Z');
  assert.equal(inviteState({ status: 'pending', expires_at: later }, now), 'open');
  assert.equal(inviteState({ status: 'pending', expires_at: '2026-12-24T00:00:00Z' }, now), 'expired');
  assert.equal(inviteState({ status: 'revoked', expires_at: later }, now), 'revoked');
  assert.equal(inviteState({ status: 'accepted', expires_at: later }, now), 'accepted');
  assert.ok(sameEmail(' Sara@Example.org', 'sara@example.org') && !sameEmail('sara@example.org', 'sara@example.com'));
});

test('only the invited address is offered Accept, and registering from an invitation returns to it', () => {
  const page = code(read('app/[locale]/invite/[token]/page.tsx')), signup = code(read('app/[locale]/(auth)/signup/page.tsx'));
  const login = code(read('app/[locale]/(auth)/login/page.tsx')), onboarding = code(read('app/[locale]/onboarding/page.tsx'));
  assert.match(page, /sameEmail\(account, found\.email\) \? \([\s\S]{0,160}onSubmit=\{accept\}/);
  assert.equal(page.match(/\{accept\}/g).length, 1);
  assert.match(page, /onAuthStateChange\(/);
  assert.doesNotMatch(page, /signOut\(/);
  assert.equal(page.match(/\{choices\}/g).length, 2);
  assert.match(signup, /signInWithOtp\(\{[\s\S]{0,120}\.\.\.\(invite && \{ invite \}\) \}, emailRedirectTo: `\$\{window\.location\.origin\}\$\{invite \? next :/);
  assert.match(login, /inviteIn\(back\) \? back :/);
  assert.match(onboarding, /api<Waiting\[\]>\("\/me\/invitations"\)[\s\S]{0,420}setWaiting\(invitations\);\s*\}, \(\) => setWaiting\("unreachable"\)\)/);
  const asks = onboarding.indexOf('waiting === "unreachable" || waiting.length > 0) return'), form = onboarding.indexOf('Tell us about your business');
  assert.ok(asks > 0 && asks < form);
  assert.match(onboarding.slice(asks, form), /\/invite\/\$\{i\.token\}/);
  assert.match(onboarding, /auth\.signOut\(\)/);
  for (const f of [signup, login, code(read('components/GoogleButton.tsx'))]) assert.doesNotMatch(f, /startsWith\("\/"\)/);
});

test('every request is held to its tab, and a changed account, business or role is not shown old figures', () => {
  const api = code(read('lib/api.ts') + read('lib/http.ts')), session = code(read('components/app/session.tsx'));
  const order = ['getOrgId()', 'auth.getSession()', 'throw new ApiError(0, "network")', 'if (!stillOurs(', 'h.set("Authorization"'].map((x) => api.indexOf(x, api.indexOf('async function headers')));
  assert.ok(order.every((at, i) => at > 0 && (i === 0 || at > order[i - 1])), order.join());
  assert.match(api, /if \(res\.status === 403\) wasDenied\(\)/);
  assert.match(session, /onAuthStateChange\(\(_e, s\) => \{ if \(stillOurs\(/);
  const leave = session.slice(session.indexOf('const leave ='), session.indexOf('window.location.replace('));
  assert.match(leave, /setMe\(null\)[\s\S]*forget\(\)/);
  assert.match(session, /if \(shown\.current && shown\.current !== now\) forget\(\)/);
  assert.match(session, /const forget = [^\n]*qc\.clear\(\); useAssistant\.getState\(\)\.forget\(\)/);
  for (const f of ['lib/api.ts', 'lib/useApi.ts', 'components/app/AppShell.tsx', 'components/app/LabPairing.tsx'])
    assert.doesNotMatch(code(read(f)), /localStorage\.(get|set|remove)Item/, f);
});

const signedIn = (id) => JSON.stringify({ expires_at: 2e9, user: { id, email: `${id}@a.test` } });
const store = (seed = {}) => {
  const m = new Map(Object.entries(seed));
  return { m, get length() { return m.size; }, key: (i) => [...m.keys()][i] ?? null, getItem: (k) => m.get(k) ?? null, setItem: (k, v) => void m.set(k, v), removeItem: (k) => void m.delete(k) };
};

test('whoever signs in second gets a sign-in of their own, and the first keeps theirs', async () => {
  const { arriving, moveTab, ownSignIn, placeFor, SIGN_IN, signInKey } = await import('../src/lib/tab.ts');
  const browser = store(), tab = store({ basira_org: 'owners-shop', basira_me: '{}' });
  assert.equal(placeFor({ email: 'owner@a.test' }, tab, browser), null);
  browser.setItem(SIGN_IN, signedIn('owner'));
  assert.equal(placeFor({ email: ' Owner@A.test' }, tab, browser), null);
  assert.equal(placeFor({ id: 'owner' }, tab, browser), null);
  const name = placeFor({ email: 'cashier@a.test' }, tab, browser);
  assert.ok(name && placeFor({ id: 'cashier' }, tab, browser));
  moveTab(name, tab);
  assert.deepEqual([...tab.m.keys()], ['basira_own']);
  assert.equal(signInKey(tab), `${SIGN_IN}:${name}`);
  assert.equal(placeFor({ email: 'cashier@a.test' }, tab, browser), name);
  browser.setItem(signInKey(tab), signedIn('cashier'));
  assert.equal(placeFor({ id: 'cashier' }, tab, browser), name);
  assert.notEqual(placeFor({ id: 'third' }, tab, browser) ?? name, name);
  assert.equal(placeFor({ id: 'owner' }, tab, browser), null);
  assert.equal(browser.getItem(SIGN_IN), signedIn('owner'));
  browser.removeItem(SIGN_IN);
  assert.equal(placeFor({ id: 'cashier' }, tab, browser), null);
  moveTab(null, tab);
  assert.equal(ownSignIn(tab), null);

  const token = (sub) => `x.${Buffer.from(JSON.stringify({ sub, name: 'سارة?>' })).toString('base64url')}.x`;
  assert.deepEqual(arriving(`#access_token=${token('new')}&type=signup`), { id: 'new' });
  for (const h of ['', '#error=expired', '#access_token=nonsense', '#access_token=a.b.c', `#access_token=${token(5)}`]) assert.equal(arriving(h), null, h);
});

test('sign-ins left by closed tabs are cleared, and those in use are not', async () => {
  const { dropAbandoned } = await import('../src/lib/tab.ts');
  const day = 86_400, now = 2e9, at = (d) => JSON.stringify({ expires_at: now - d * day });
  const browser = store({ 'basira-auth': at(90), 'basira-auth:old': at(8), 'basira-auth:bad': '{', 'basira-auth:asleep': at(6), 'basira-auth:open': at(-0.04), other: 'x' });
  dropAbandoned(browser, now * 1000);
  assert.deepEqual([...browser.m.keys()], ['basira-auth', 'basira-auth:asleep', 'basira-auth:open', 'other']);
});

test('every way in chooses its place first, and no tab turns into another account', () => {
  const client = code(read('lib/supabase.ts')), session = code(read('components/app/session.tsx'));
  assert.ok(client.indexOf('moveTab(placeFor(who') > 0 && client.indexOf('moveTab(placeFor(who') < client.indexOf('client = open(signInKey('));
  assert.match(client, /if \(!stays && data\.session\) moveTab\(/);
  const login = code(read('app/[locale]/(auth)/login/page.tsx'));
  assert.match(login, /await signInAs\(/);
  assert.match(login, /if \(moved\) return window\.location\.replace\(/);
  assert.doesNotMatch(login, /supabase\(\)\.auth\.(signInWithPassword|signUp)/);
  assert.match(code(read('lib/api.ts')), /ownSignIn\(sessionStorage\) \? sessionStorage : localStorage/);
  assert.doesNotMatch(session, /localStorage|followed/i);
  assert.match(session, /window\.location\.replace\(`\/\$\{locale\}\/login\?next=/);
});

test('a new password is only asked for after a working reset link, and for the account it belongs to', async () => {
  const { resetToken } = await import('../src/lib/tab.ts');
  assert.equal(resetToken('#access_token=a.b.c&type=recovery'), 'a.b.c');
  for (const h of ['', '#error=access_denied&error_code=otp_expired', '#type=recovery', '#access_token=a.b.c', '#access_token=a.b.c&type=signup']) assert.equal(resetToken(h), null, h);
  const client = code(read('lib/supabase.ts')), page = code(read('app/[locale]/(auth)/reset-password/page.tsx'));
  assert.ok(client.indexOf('reset = resetToken(') > 0 && client.indexOf('reset = resetToken(') < client.indexOf('client = open(signInKey('));
  assert.match(client, /s && reset && s\.access_token === reset \?/);
  assert.ok(page.indexOf('if (!who) return') > 0 && page.indexOf('if (!who) return') < page.indexOf('<form'));
  assert.match(page, /data\.session\?\.user\.id !== who\.id[\s\S]{0,80}setWho\(null\)[\s\S]{0,80}updateUser\(/);
  assert.match(page, /\{who\.email\}/);
});

test('everybody new proves the address first, then replaces any password chosen before them', async () => {
  const { mustChoosePassword } = await import('../src/lib/invite.ts');
  const token = (...methods) => `x.${Buffer.from(JSON.stringify({ name: 'سارة?>', amr: methods.map((method) => ({ method })) })).toString('base64url')}.x`;
  assert.equal(mustChoosePassword(token('otp'), ['email']), true);
  assert.equal(mustChoosePassword(token('oauth'), ['google', 'email']), true);
  assert.equal(mustChoosePassword(token('oauth'), ['google']), false);
  assert.equal(mustChoosePassword(token('password'), ['email']), false);
  for (const odd of ['', 'a.b.c', 'x.e30.x']) assert.equal(mustChoosePassword(odd, ['email']), true, odd);
  const signup = code(read('app/[locale]/(auth)/signup/page.tsx')), page = code(read('app/[locale]/invite/[token]/page.tsx')), onboarding = code(read('app/[locale]/onboarding/page.tsx'));
  assert.doesNotMatch(signup, /auth\.signUp|type="password"|form\.password/);
  assert.match(code(read('lib/supabase.ts')), /updateUser\(\{ password \}\);\s*if \(error && error\.code !== "same_password"\) throw error/);
  assert.ok(page.indexOf('await choosePassword(password)') > 0 && page.indexOf('await choosePassword(password)') < page.indexOf('/accept`'));
  assert.match(onboarding, /setChoose\(!orgs\.length && mustChoosePassword\(/);
  assert.ok(onboarding.indexOf('if (choose) return') > 0 && onboarding.indexOf('if (choose) return') < onboarding.indexOf('Tell us about your business'));
  assert.match(onboarding, /await choosePassword\(password\);\s*setChoose\(false\)/);
  assert.match(onboarding, /\{i\.token && <Button href=/);
});

test('a long file in the cashier folder is imported by itself, and nothing in the folder is passed over in silence', () => {
  const files = code(read('lib/folder/files.ts')), watch = code(read('lib/folder/watch.ts')), panel = code(read('components/app/connect/FolderConnect.tsx'));
  assert.match(files, /large && \(!TABLE\.test\(name\) \|\| file\.size > MAX_FILE_MB/);
  assert.match(watch, /o\.status === "import"\) imports\.push\(found\)/);
  assert.match(watch, /sendFile<[\s\S]{0,60}\(found\.file/);
  assert.match(watch, /ORDER = \["products"[^\]]*"sales"\]/);
  for (const kind of ['needManager', 'tooLarge', 'refused', 'older']) assert.match(panel, new RegExp(`progress\\?\\.${kind}`), kind);
  assert.match(panel, /f\.link && canManage/);
  assert.doesNotMatch(panel, /3 MB|3 ميغا/);
});

test('clearing a shop needs its name typed, and a plan is not switched from the page', () => {
  const settings = code(read('app/[locale]/app/settings/page.tsx'));
  const danger = settings.slice(settings.indexOf('function DangerCard'), settings.indexOf('function BranchesCard'));
  assert.match(danger, /if \(!matches \|\| clear\.isPending\) return;/);
  assert.match(danger, /clear\.mutate\(\{ shop_name: typed \}/);
  assert.match(danger, /disabled=\{!matches\}/);
  const billing = code(read('app/[locale]/app/settings/billing/page.tsx'));
  assert.doesNotMatch(billing, /useApiMutation|PATCH/);
  assert.match(billing, /href=\{`\/\$\{locale\}\/contact`\}/);
});

test('every page is sent with its content rules', () => {
  const config = readFileSync(new URL('../next.config.ts', import.meta.url), 'utf8');
  assert.match(config, /"Content-Security-Policy", value: "frame-ancestors 'none'; object-src 'none'; base-uri 'self'"/);
  assert.match(config, /Content-Security-Policy-Report-Only/);
});
