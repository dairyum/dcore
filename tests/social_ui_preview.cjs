const { chromium } = require('playwright');
const path = require('path');
(async () => {
  const browser = await chromium.launch({ headless: true });
  const page = await browser.newPage({ viewport: { width: 390, height: 844 }, deviceScaleFactor: 1 });
  const errors=[];
  page.on('pageerror', err => errors.push(err.message));
  await page.route('**/api/me', route => route.fulfill({ status: 401, json: { authenticated: false } }));
  await page.addInitScript(() => { window.Telegram={ WebApp:{ initData:'offline-fixture-only', ready(){}, expand(){} } }; });
  await page.route('**/api/telegram/wallet', route => route.fulfill({ json:{
    user:{name:'Dairyum',username:'dairyum'}, total_usd:127.34, level:20,xp:1250,next_level_xp:8944,
    mining:{blocks:12580,streak:7},balances:[{symbol:'DTEM',amount:2500,network:'wax',precision:8,usd:75},{symbol:'BAN',amount:1200,network:'banano',precision:8,usd:32.34},{symbol:'NOVO',amount:50000,network:'wax',precision:8,usd:20}],
    history:[{type:'tip',amount:10,token:'BAN',status:'confirmed'},{type:'mine',amount:.00421,token:'DTEM',status:'confirmed'}]
  }}));
  await page.goto('http://127.0.0.1:5579/telegram');
  await page.getByText('Welcome back, Dairyum').waitFor();
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth > innerWidth);
  if (overflow) throw new Error('Telegram layout overflows mobile viewport');
  await page.screenshot({path:path.resolve('assets/social/telegram-preview.png'),fullPage:true});
  await page.setViewportSize({width:960,height:320});
  let polls=0;
  await page.route('**/api/overlay/events**', route => route.fulfill({json: ++polls === 1 ? {events:[],cursor:'1|'} : {events:[{id:'sample',sender:'Dairyum',amount:10,symbol:'BAN'}],cursor:'2|sample'}}));
  await page.goto('http://127.0.0.1:5579/overlay/tips#offline-test-token-not-a-real-source');
  await page.getByText('Thank you,').waitFor();
  await page.waitForFunction(() => getComputedStyle(document.querySelector('.obs-alert')).opacity === '1');
  const transparent = await page.evaluate(() => getComputedStyle(document.documentElement).backgroundColor === 'rgba(0, 0, 0, 0)');
  if (!transparent) throw new Error('OBS source must have a transparent page background');
  await page.screenshot({path:path.resolve('assets/social/obs-preview.png'),omitBackground:true});
  if (errors.length) throw new Error(errors.join('\n'));
  console.log('Mobile Telegram wallet and animated OBS overlay rendered without browser errors.');
  await browser.close();
})().catch(error=>{console.error(error);process.exit(1)});
