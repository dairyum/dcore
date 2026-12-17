// Offline browser integration check: no Discord or database requests are sent.
const { chromium } = require('playwright');
const { execFileSync } = require('child_process');
const path = require('path');
const assert = require('assert/strict');
const actions = JSON.parse(execFileSync('python', ['-c',
  'import json; from tools.server_control_specs import ACTIONS; print(json.dumps(list(ACTIONS.values())))'
], { encoding: 'utf8' }));
const guild = '123456789012345678', other = '223456789012345678';
const role = '423456789012345678';
const dist = path.resolve('dashboard/dist');

(async () => {
  const browser = await chromium.launch({ headless: true });
  try {
    const page = await browser.newPage({ viewport: { width: 1440, height: 1050 } });
    const errors = [], submissions = [];
    let lastJob, applied = false;
    page.on('pageerror', error => errors.push(error.message));
    await page.route('**/*', async route => {
      const url = new URL(route.request().url());
      if (url.hostname !== 'localhost') return route.abort();
      if (url.pathname.startsWith('/api/')) {
        let body = {};
        if (url.pathname === '/api/me') body = { authenticated: true, is_admin: false, user: { id: '323456789012345678', username: 'Demo administrator' } };
        else if (url.pathname === '/api/server-config/guilds') body = { guilds: [{ id: guild, name: 'NovoPangea' }, { id: other, name: 'Second community' }] };
        else if (url.pathname === '/api/server-config/welcome') body = { config: { enabled: false, message: 'Welcome {user}' }, channels: [] };
        else if (url.pathname === '/api/server-config/rolemenus') body = { menus: [], channels: [], roles: [] };
        else if (url.pathname === '/api/server-config/control') {
          const first = url.searchParams.get('guild_id') === guild;
          body = { actions, worker_online: true, channels: [], categories: [], roles: [{ id: role, name: 'NOVO Holder' }], tokens: ['NOVO'],
            permissions: { manage_guild: true, manage_roles: true, administrator: first }, jobs: lastJob && first ? [lastJob] : [],
            resources: { nft_roles: applied && first ? [{ id: 'rule', collection: 'novopangeaio', role_id: role, source: 'both', min_count: 2 }] : [],
              lp_roles: [], rains: [], products: [], launches: [], mining: {}, tickets: {}, store: {}, prefix: {}, security: {} } };
        } else if (url.pathname === '/api/server-config/monitor') {
          const panel = url.searchParams.get('panel');
          if (panel === 'history') body = { rows: [{ id: 'f'.repeat(32), kind: 'prefix', before: { prefix: '.' }, after: { prefix: '!' },
            actor_name: 'Demo administrator', source: 'discord', created: new Date().toISOString(), restorable: true }] };
          else if (panel === 'permissions') body = { report: { checked_at: new Date().toISOString(), bot_top_role: 'DCORE', scope: 'Configured features only.',
            issues: [{ feature: 'NFT holders', target: 'NOVO Holder', detail: 'This role is above DCORE.', fix: 'Move DCORE above NOVO Holder in Server Settings → Roles.' }] } };
          else body = { run: { status: 'completed', total: 1, processed: 1, started_at: new Date().toISOString(), next_at: new Date(Date.now() + 3600000).toISOString() },
            rows: [{ user_id: '323456789012345678', role_id: role, member_name: 'Demo holder', state: 'removed', reason: 'insufficient_capital', checked_at: new Date().toISOString(),
              policies: [{ kind: 'lp', pool_id: 7, reason: 'insufficient_capital', principal_usd: '20', minimum_usd: '25' }] }], events: [] };
        } else if (url.pathname.startsWith('/api/server-config/restore-preview/')) {
          body = { history_id: 'f'.repeat(32), kind: 'prefix', current: { prefix: '!' }, target: { prefix: '.' } };
        } else if (url.pathname === '/api/server-config/actions') {
          submissions.push(route.request().postDataJSON());
          assert.equal(route.request().headers()['x-dcore-action'], '1');
          lastJob = { id: 'demo-request-' + submissions.length, action: submissions.at(-1).action, status: 'queued', created: new Date().toISOString(), results: [] };
          body = { job: lastJob };
        } else if (url.pathname.startsWith('/api/server-config/actions/')) {
          applied = true;
          const messages = { 'nft.set': 'Holder role configured: **novopangeaio** → <@&' + role + '>.',
            'verification.run': 'Holder verification completed in offline test.', 'permissions.scan': 'Permissions checked in offline test.', 'config.restore': 'Settings restored in offline test.' };
          lastJob = { ...lastJob, status: 'done', results: [{ content: messages[lastJob.action] }] };
          body = { job: lastJob };
        }
        return route.fulfill({ json: body });
      }
      const asset = url.pathname.startsWith('/assets/') ? path.join(dist, url.pathname) : path.join(dist, 'index.html');
      return route.fulfill({ path: asset, contentType: asset.endsWith('.js') ? 'application/javascript' : asset.endsWith('.css') ? 'text/css' : 'text/html' });
    });
    await page.goto('http://localhost:5586/server-settings');
    await page.getByRole('button', { name: 'NovoPangea', exact: true }).click();
    await page.getByRole('button', { name: 'Configure NFT holder role', exact: true }).click();
    const form = page.getByRole('form', { name: 'Configure NFT holder role' });
    await form.getByLabel('Reward role', { exact: true }).selectOption(role);
    await form.getByLabel('Minimum NFTs', { exact: true }).fill('2');
    await form.getByRole('button', { name: 'Review action', exact: true }).click();
    assert.match(await form.innerText(), /@NOVO Holder/);
    assert.equal(submissions.length, 0, 'Review must not execute the action');
    await form.getByRole('button', { name: 'Apply to server', exact: true }).click();
    await page.getByRole('heading', { name: 'Processed', exact: true }).waitFor();
    assert.equal(submissions.length, 1);
    assert.equal(submissions[0].guild_id, guild);
    assert.equal(submissions[0].payload.min_count, 2);
    assert.equal(submissions[0].payload.role, role);
    assert.equal(submissions[0].payload.source, 'both');
    assert.match(await page.locator('.server-job-response').innerText(), /@NOVO Holder/);
    await page.getByRole('button', { name: 'Edit NFT rule', exact: true }).waitFor();
    await page.getByRole('button', { name: 'Verifications', exact: true }).click();
    await page.getByText('Demo holder', { exact: true }).waitFor();
    assert.match(await page.locator('.server-oversight').innerText(), /Principal below the required minimum/);
    await page.getByRole('button', { name: 'Check holders now', exact: true }).click();
    await page.getByText('Holder verification completed in offline test.', { exact: true }).waitFor();
    assert.equal(submissions.at(-1).action, 'verification.run');
    await page.getByRole('button', { name: 'Bot permissions', exact: true }).click();
    await page.getByText('This role is above DCORE.', { exact: true }).waitFor();
    assert.match(await page.locator('.server-oversight').innerText(), /Move DCORE above/);
    await page.getByRole('button', { name: 'Check bot permissions', exact: true }).click();
    await page.getByText('Permissions checked in offline test.', { exact: true }).waitFor();
    await page.getByRole('button', { name: 'Configuration history', exact: true }).click();
    await page.getByRole('button', { name: 'Review previous settings', exact: true }).click();
    await page.getByRole('region', { name: 'Review restoration', exact: true }).waitFor();
    assert.equal(submissions.length, 3, 'Restoration preview must not apply changes');
    await page.getByRole('button', { name: 'Restore these settings', exact: true }).click();
    await page.getByText('Settings restored in offline test.', { exact: true }).waitFor();
    assert.equal(submissions.at(-1).action, 'config.restore');
    assert.deepEqual(submissions.at(-1).payload, { history_id: 'f'.repeat(32) });
    if (process.env.SERVER_CONTROL_SCREENSHOT) await page.screenshot({ path: process.env.SERVER_CONTROL_SCREENSHOT, fullPage: true });
    await page.setViewportSize({ width: 390, height: 844 });
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth), false, 'Mobile layout must fit the screen');
    for (const section of ['Verifications', 'Bot permissions', 'Configuration history']) {
      await page.getByRole('button', { name: section, exact: true }).click();
      await page.locator('.server-oversight').waitFor();
      assert.equal(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth), false, section + ' must fit mobile');
    }
    if (process.env.SERVER_CONTROL_SCREENSHOT) await page.screenshot({ path: process.env.SERVER_CONTROL_SCREENSHOT.replace('.png', '-mobile.png'), fullPage: true });
    await page.getByRole('button', { name: 'Second community', exact: true }).click();
    await page.getByText('No holder roles configured yet.', { exact: true }).waitFor();
    assert.equal(await page.getByRole('heading', { name: 'Processed', exact: true }).count(), 0, 'Job state must not leak across servers');
    await page.getByRole('button', { name: 'Protection', exact: true }).click();
    await page.getByRole('button', { name: 'Configure anti-raid', exact: true }).click();
    assert.equal(await page.getByRole('button', { name: 'Review action', exact: true }).isDisabled(), true, 'An administrator-only action must be disabled');
    assert.deepEqual(errors, []);
    console.log('Desktop and mobile: verification results, permission guidance, reviewed restoration, actions and server isolation passed.');
  } finally { await browser.close(); }
})().catch(error => { console.error(error); process.exitCode = 1; });
