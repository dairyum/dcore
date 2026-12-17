const fetch = require('cross-fetch');
const { atomicmarket } = require('./atomicmarket');
const { neftyDrops } = require('./drops');
const {
  WEBHOOK_URL, CHECK_INTERVAL_MS, DROPS_CHECK_INTERVAL_MS, SCHEMAS,
  ATOMICHUB_DROP_IDS, ATOMICHUB_DROP_RECIPIENT,
} = require('./config');
const { sleep } = require('./etc');
const fs = require('fs').promises;
const path = require('path');

const COLLECTION_NAME = 'novopangeaio';
const SALE_IDS_FILE = path.join(__dirname, 'lastSaleId.json');
const DROP_IDS_FILE = path.join(__dirname, 'lastDropId.json');
const ONE_WEEK_MS = 7 * 24 * 60 * 60 * 1000;

const IPFS_GATEWAYS = [
  'https://gateway.pinata.cloud/ipfs/',
  'https://atomichub-ipfs.com/ipfs/',
  'https://ipfs.io/ipfs/',
  'https://dweb.link/ipfs/',
  'https://w3s.link/ipfs/',
];

const SCHEMA_CATEGORIES = {};
for (const s of SCHEMAS) {
  if (s.name !== '__all__') {
    SCHEMA_CATEGORIES[s.name.toLowerCase()] = s.category;
  }
}

let waxPriceUSD = 0.25;
let lastPriceUpdate = 0;

async function getWaxPrice() {
  const now = Date.now();
  if (now - lastPriceUpdate > 5 * 60 * 1000) {
    try {
      const response = await fetch('https://api.coingecko.com/api/v3/simple/price?ids=wax&vs_currencies=usd');
      const data = await response.json();
      waxPriceUSD = data.wax?.usd || 0.25;
      lastPriceUpdate = now;
      console.log(`[PRICE] WAX price updated: ${waxPriceUSD} USD`);
    } catch (e) {
      console.error(`[PRICE] Error getting WAX price: ${e.message}`);
    }
  }
  return waxPriceUSD;
}

function categorizeBySchema(schemaName) {
  return SCHEMA_CATEGORIES[(schemaName || '').toLowerCase()] || 'general';
}

function getWebhookForCategory() {
  return WEBHOOK_URL;
}

function getCategoryLabel(category) {
  switch (category) {
    case 'keys': return 'Keys';
    case 'drops': return 'Official Drop';
    case 'land': return 'Land';
    case 'building': return 'Building';
    case 'workers': return 'Workers';
    default: return 'General';
  }
}

function getCategoryColor(category) {
  switch (category) {
    case 'keys': return 0xFFD700;
    case 'drops': return 0x00FF7F;
    case 'land': return 0x2ECC71;
    case 'building': return 0xE67E22;
    case 'workers': return 0x3498DB;
    default: return 0x5865F2;
  }
}

async function loadState() {
  try {
    const data = JSON.parse(await fs.readFile(SALE_IDS_FILE, 'utf8'));
    const saleIds = new Set((data.saleIds || []).map(id => parseInt(id)));
    const lastWeekReset = parseInt(data.lastWeekReset) || 0;
    console.log(`Loaded ${saleIds.size} processed saleIds | Last week reset: ${new Date(lastWeekReset).toISOString()}`);
    return { saleIds, lastWeekReset };
  } catch {
    console.log('No state file found, starting fresh');
    return { saleIds: new Set(), lastWeekReset: 0 };
  }
}

async function saveState(saleIds, lastWeekReset) {
  try {
    await fs.writeFile(SALE_IDS_FILE, JSON.stringify({ saleIds: [...saleIds], lastWeekReset }));
  } catch (e) {
    console.error(`Failed to save state: ${e.message}`);
  }
}

// AtomicHub drop sales: `cursor` is the time already read up to, `seen` the
// sales already handled at or after it (Hyperion's `after` is inclusive).
// Not part of the weekly reset, so past sales are never posted again.
let atomicHubState = { cursor: null, seen: {} };

async function loadDropState() {
  try {
    const data = JSON.parse(await fs.readFile(DROP_IDS_FILE, 'utf8'));
    atomicHubState = { cursor: data.atomicHub?.cursor || null, seen: data.atomicHub?.seen || {} };
    const processedTrxIds = new Set(data.processedTrxIds || []);
    const lastWeekReset = parseInt(data.lastWeekReset) || 0;
    console.log(`Loaded ${processedTrxIds.size} processed drop trxIds | Last week reset: ${new Date(lastWeekReset).toISOString()}`);
    return { processedTrxIds, lastWeekReset };
  } catch {
    console.log('No drop state file found, starting fresh');
    return { processedTrxIds: new Set(), lastWeekReset: 0 };
  }
}

async function saveDropState(processedTrxIds, lastWeekReset) {
  try {
    await fs.writeFile(DROP_IDS_FILE, JSON.stringify({ processedTrxIds: [...processedTrxIds], lastWeekReset, atomicHub: atomicHubState }));
  } catch (e) {
    console.error(`Failed to save drop state: ${e.message}`);
  }
}

async function fetchAllRecentSales(maxSales) {
  let page = 1;
  let allSales = [];
  let hasMore = true;

  while (hasMore) {
    const queryParams = {
      state: 3,
      collection_name: COLLECTION_NAME,
      page: page,
      limit: 100,
      order: 'desc',
      sort: 'updated',
    };

    const sales = await atomicmarket.getSales(queryParams);
    console.log(`  [all] Fetched ${sales.data?.length || 0} sales (page ${page})`);

    if (!sales.data || sales.data.length === 0) {
      hasMore = false;
      break;
    }

    allSales = allSales.concat(sales.data);

    if (allSales.length >= maxSales) {
      allSales = allSales.slice(0, maxSales);
      hasMore = false;
      break;
    }

    if (sales.data.length < 100) {
      hasMore = false;
    } else {
      page++;
    }
  }

  return allSales;
}

async function startSaleMonitor() {
  let { saleIds, lastWeekReset } = await loadState();
  let isFirstRun = saleIds.size === 0;

  while (true) {
    try {
      const now = Date.now();
      const oneWeekAgo = now - ONE_WEEK_MS;

      const weekStart = new Date();
      weekStart.setUTCHours(0, 0, 0, 0);
      weekStart.setUTCDate(weekStart.getUTCDate() - weekStart.getUTCDay());
      const currentWeekMs = weekStart.getTime();

      if (lastWeekReset < currentWeekMs) {
        console.log(`Weekly reset — clearing processed IDs (was ${saleIds.size})`);
        saleIds.clear();
        lastWeekReset = currentWeekMs;
        await saveState(saleIds, lastWeekReset);
      }

      console.log(`\n=== Checking sales for ${COLLECTION_NAME} ===`);

      const maxSales = isFirstRun ? 500 : 200;

      const allSales = await fetchAllRecentSales(maxSales);

      if (allSales.length === 0) {
        console.log('No sales found');
      } else {
        const recentSales = allSales.filter(sale => {
          const t = parseInt(sale.updated_at_time) || 0;
          return t > 0 && t >= oneWeekAgo;
        });

        console.log(`Total fetched: ${allSales.length}, Within 1 week: ${recentSales.length}`);

        const newSales = recentSales.filter(s => !saleIds.has(parseInt(s.sale_id)));
        console.log(`New sales to process: ${newSales.length}`);

        for (const sale of newSales) {
          const saleId = parseInt(sale.sale_id);
          const schemaName = sale.assets?.[0]?.schema?.schema_name || 'unknown';
          const assetName = sale.assets?.[0]?.name || 'Unknown NFT';
          const category = categorizeBySchema(schemaName);

          console.log(`Processing sale #${saleId}: ${assetName} (schema: ${schemaName}) [${getCategoryLabel(category)}]`);

          const processed = await processSale(saleId, sale.buyer, sale.seller, sale.price, category);
          if (processed) {
            saleIds.add(saleId);
          }

          if (saleIds.size % 10 === 0) {
            await saveState(saleIds, lastWeekReset);
          }
        }
      }

      await saveState(saleIds, lastWeekReset);
      console.log(`\nSaved ${saleIds.size} processed saleIds`);

      isFirstRun = false;
    } catch (e) {
      console.error(`Error: ${e.message}`);
      if (e.message.includes('Status: 5') || e.message.includes('Status: 403')) {
        await sleep(120000);
      }
    }

    console.log(`Waiting ${CHECK_INTERVAL_MS / 1000}s before next check...`);
    await sleep(CHECK_INTERVAL_MS);
  }
}

async function processSale(saleId, buyer, seller, price, category) {
  await sleep(1000);
  let sale;
  try {
    sale = await atomicmarket.getSale(saleId.toString());
  } catch (e) {
    console.error(`Failed to get sale #${saleId}: ${e.message}`);
    return false;
  }

  if (!sale.data?.assets?.length) {
    console.log(`Sale #${saleId} has no assets, skipping`);
    return false;
  }

  const webhookUrl = getWebhookForCategory(category);
  if (!webhookUrl) {
    console.warn(`No webhook for category: ${category}, skipping sale #${saleId}`);
    return false;
  }

  let saleProcessed = false;
  for (const asset of sale.data.assets) {
    const assetCollection = asset.collection?.collection_name || 'unknown';
    if (assetCollection !== COLLECTION_NAME) continue;

    const assetName = asset.name || 'Unknown NFT';
    const schemaName = asset.schema?.schema_name || 'unknown';
    console.log(`Sending Sale #${saleId}: ${assetName} (schema: ${schemaName}) [${getCategoryLabel(category)}]`);

    const embed = await createEmbed(asset, buyer || sale.data.seller, sale.data.seller, sale.data.price, saleId, category);

    let finalWebhookUrl = webhookUrl;
    if (!finalWebhookUrl.includes('?wait=')) {
      finalWebhookUrl += '?wait=true';
    }

    try {
      const r = await fetch(finalWebhookUrl, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ embeds: [embed] }),
      });

      if (!r.ok) {
        const text = await r.text();
        console.error(`Webhook failed for Sale #${saleId} [${getCategoryLabel(category)}]: ${r.status} ${text.substring(0, 200)}`);
        return false;
      }

      console.log(`Webhook sent for Sale #${saleId} [${getCategoryLabel(category)}] -> ${schemaName}`);
      saleProcessed = true;
    } catch (e) {
      console.error(`Webhook error for Sale #${saleId}: ${e.message}`);
      return false;
    }
  }

  return saleProcessed;
}

async function probeImageUrl(imgHash) {
  if (!imgHash) return undefined;
  for (const gateway of IPFS_GATEWAYS) {
    const url = `${gateway}${imgHash}`;
    try {
      const controller = new AbortController();
      const timeout = setTimeout(() => controller.abort(), 6000);
      // GET (not HEAD): several IPFS gateways (e.g. atomichub-ipfs.com) reject HEAD with 403/405
      // even though the resource is available via GET, which made the probe falsely fail.
      const r = await fetch(url, { method: 'GET', headers: { Range: 'bytes=0-0' }, signal: controller.signal });
      clearTimeout(timeout);
      const contentType = r.headers.get('content-type') || '';
      // Some gateways (e.g. atomichub-ipfs.com) return HTTP 200/206 for a broken/HTML
      // error page instead of the actual asset, so status alone isn't enough — verify
      // the response is really an image before trusting the URL.
      if ((r.ok || r.status === 206) && contentType.startsWith('image/')) {
        console.log(`[IMG] Resolved via ${gateway}`);
        return url;
      }
    } catch {}
  }
  console.log(`[IMG] All gateways failed for ${imgHash.substring(0, 20)}..., using primary`);
  return `${IPFS_GATEWAYS[0]}${imgHash}`;
}

async function createEmbed(asset, buyer, seller, price, saleId, category) {
  const waxUSD = await getWaxPrice();
  const waxAmount = price?.amount ? Number(price.amount) / 100000000 : 0;
  const priceUSD = (waxAmount * waxUSD).toFixed(2);

  const assetName = asset.name?.trim() || 'Unknown NFT';
  const collectionName = asset.collection?.collection_name || 'Unknown Collection';
  const schemaName = asset.schema?.schema_name || 'unknown';
  const buyerName = buyer || 'Unknown Buyer';
  const sellerName = seller || 'Unknown Seller';
  const priceValue = price?.amount && price?.token_symbol
    ? `${waxAmount.toFixed(2)} ${price.token_symbol} (${priceUSD} USD)`
    : 'Unknown Price';

  const imageSources = [
    asset.template?.immutable_data?.img,
    asset.data?.img,
    asset.template?.mutable_data?.img
  ];

  let imgHash;
  for (const img of imageSources) {
    if (img && typeof img === 'string' && img.trim() !== '') {
      imgHash = img;
      break;
    }
  }

  let imageUrl;
  if (imgHash) {
    if (imgHash.startsWith('http://') || imgHash.startsWith('https://')) {
      imageUrl = imgHash;
    } else {
      imageUrl = await probeImageUrl(imgHash);
    }
  }

  const embed = {
    author: {
      name: `${collectionName} — ${getCategoryLabel(category)}`,
      icon_url: asset.collection?.img ? `${IPFS_GATEWAYS[0]}${asset.collection.img}` : undefined,
    },
    title: assetName,
    color: getCategoryColor(category),
    fields: [
      { name: 'Buyer', value: buyerName, inline: true },
      { name: 'Seller', value: sellerName, inline: true },
      { name: '\u200b', value: '\u200b' },
      { name: 'Price', value: priceValue, inline: true },
      { name: 'Sale Link', value: `[View Sale](https://wax.atomichub.io/market/sale/${saleId})`, inline: true },
    ],
    timestamp: new Date().toISOString(),
    footer: { text: `Sale ID: ${saleId} | Schema: ${schemaName}` },
  };

  if (imageUrl) {
    embed.thumbnail = { url: imageUrl };
    embed.image = { url: imageUrl };
  }

  return embed;
}

const TEMPLATE_CACHE = new Map();

async function getTemplateInfo(collectionName, templateId) {
  const cacheKey = `${collectionName}:${templateId}`;
  if (TEMPLATE_CACHE.has(cacheKey)) return TEMPLATE_CACHE.get(cacheKey);

  try {
    const { atomicmarket } = require('./atomicmarket');
    const url = `${atomicmarket.baseUrl}/atomicassets/v1/templates/${collectionName}/${templateId}`;
    const r = await fetch(url, {
      headers: { 'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36' },
      signal: AbortSignal.timeout(10000),
    });
    if (!r.ok) throw new Error(`HTTP ${r.status}`);
    const d = await r.json();
    const info = d.data || null;
    TEMPLATE_CACHE.set(cacheKey, info);
    return info;
  } catch (e) {
    console.error(`[DROPS] Template lookup failed for ${cacheKey}: ${e.message}`);
    TEMPLATE_CACHE.set(cacheKey, null);
    return null;
  }
}

async function createDropEmbed(dropClaim) {
  const isAtomicHub = dropClaim.source === 'atomichub';
  const collectionName = dropClaim.collection_name || COLLECTION_NAME;
  // AtomicHub claims carry the exact WAX/USD rate the drop was paid at.
  const waxUSD = dropClaim.usd_per_wax || await getWaxPrice();
  const amountStr = dropClaim.amount_paid || '0 WAX';
  const waxAmount = parseFloat(amountStr) || 0;
  const priceUSD = (waxAmount * waxUSD).toFixed(2);
  const priceValue = `${waxAmount.toFixed(2)} WAX ($${priceUSD} USD)`;

  const mint = dropClaim.mints?.[0] || dropClaim.mint_info || {};
  const schemaName = mint.schema_name || 'unknown';
  const templateId = mint.template_id;

  let assetName = 'Unknown NFT';
  let imgHash;
  let collectionImg;

  if (templateId) {
    const tplInfo = await getTemplateInfo(collectionName, templateId);
    if (tplInfo) {
      assetName = tplInfo.immutable_data?.name || tplInfo.name || assetName;
      imgHash = tplInfo.immutable_data?.img || tplInfo.img;
      collectionImg = tplInfo.collection?.img;
    }
  }

  let imageUrl;
  if (imgHash) {
    if (imgHash.startsWith('http://') || imgHash.startsWith('https://')) {
      imageUrl = imgHash;
    } else {
      imageUrl = await probeImageUrl(imgHash);
    }
  }

  const quantity = dropClaim.quantity || dropClaim.mints?.length || 1;
  const perItemPrice = quantity > 1 ? waxAmount / quantity : waxAmount;
  const perItemUSD = (perItemPrice * waxUSD).toFixed(2);
  const pricePerItem = quantity > 1
    ? `${perItemPrice.toFixed(2)} WAX ($${perItemUSD} USD) each`
    : priceValue;

  const fields = [
    { name: 'Buyer', value: dropClaim.claimer || 'Unknown', inline: true },
    {
      name: 'Drop ID',
      value: isAtomicHub
        ? `[#${dropClaim.drop_id}](https://wax.atomichub.io/drops/${dropClaim.drop_id})`
        : `#${dropClaim.drop_id}`,
      inline: true,
    },
    { name: '\u200b', value: '\u200b' },
    { name: 'Total Paid', value: priceValue, inline: true },
    { name: 'Price/Item', value: pricePerItem, inline: true },
  ];

  if (quantity > 1) {
    fields.push({ name: 'Quantity', value: `${quantity} NFTs`, inline: true });
  }

  fields.push(
    { name: 'Schema', value: schemaName, inline: true },
    { name: 'Transaction', value: `[View TX](https://waxblock.io/transaction/${dropClaim.trx_id})`, inline: true },
  );

  const embed = {
    author: {
      name: `${collectionName} — ${isAtomicHub ? 'AtomicHub Drop' : 'Official Drop'}`,
      icon_url: isAtomicHub
        ? (collectionImg ? `${IPFS_GATEWAYS[0]}${collectionImg}` : undefined)
        : `https://ipfs.io/ipfs/QmR2epZFJKpNuxeKggnMiKPjabLVt7p3hrZtqyNgmJC54z`,
    },
    title: dropClaim.drop_name || assetName,
    color: getCategoryColor('drops'),
    fields,
    timestamp: dropClaim.timestamp ? new Date(dropClaim.timestamp + 'Z').toISOString() : new Date().toISOString(),
    footer: { text: `Drop ID: ${dropClaim.drop_id} | Schema: ${schemaName} | Template: ${templateId || '?'}` },
  };

  if (imageUrl) {
    embed.thumbnail = { url: imageUrl };
    embed.image = { url: imageUrl };
  }

  return embed;
}

function toIso(hyperionTime) {
  return hyperionTime.endsWith('Z') ? hyperionTime : `${hyperionTime}Z`;
}

async function postDropWebhook(embed) {
  let url = getWebhookForCategory('drops');
  if (!url) return false;
  if (!url.includes('?wait=')) url += '?wait=true';
  const r = await fetch(url, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ embeds: [embed] }),
  });
  if (!r.ok) {
    const text = await r.text();
    throw new Error(`webhook ${r.status} ${text.substring(0, 200)}`);
  }
  return true;
}

// Posts every new sale of the AtomicHub drops in ATOMICHUB_DROP_IDS. Sales are
// handled oldest first and the cursor only moves past a sale once it is posted,
// so a failure (API or webhook) is retried on the next check.
async function checkAtomicHubDrops(persist) {
  if (ATOMICHUB_DROP_IDS.length === 0) return;
  const label = ATOMICHUB_DROP_IDS.map(id => `#${id}`).join(', ');

  if (!atomicHubState.cursor) {
    // First start: begin from now instead of posting every past sale.
    atomicHubState.cursor = new Date().toISOString();
    console.log(`[ATOMICHUB] Watching drops ${label} for new sales from ${atomicHubState.cursor}`);
    await persist();
    return;
  }

  console.log(`\n=== Checking AtomicHub drops ${label} (${ATOMICHUB_DROP_RECIPIENT}) since ${atomicHubState.cursor} ===`);
  const { payouts, scannedUntil } = await neftyDrops.getAtomicHubPayouts(
    ATOMICHUB_DROP_RECIPIENT, ATOMICHUB_DROP_IDS, atomicHubState.cursor);
  const fresh = payouts.filter(p => !atomicHubState.seen[p.key]);
  console.log(`[ATOMICHUB] Sales found: ${payouts.length}, New: ${fresh.length}`);

  let allHandled = true;
  try {
    for (const payout of fresh) {
      const claim = await neftyDrops.getAtomicHubClaim(payout);
      if (claim) {
        console.log(`[ATOMICHUB] Posting drop #${claim.drop_id} by ${claim.claimer} — ${claim.amount_paid} (${claim.quantity} items)`);
        if (!await postDropWebhook(await createDropEmbed(claim))) {
          console.warn('[ATOMICHUB] No webhook configured (WEBHOOK_URL), skipping');
          allHandled = false;
          break;
        }
      }
      atomicHubState.seen[payout.key] = toIso(payout.timestamp);
      atomicHubState.cursor = toIso(payout.timestamp);
      await sleep(1000);
    }
  } catch (e) {
    allHandled = false;
    console.error(`[ATOMICHUB] Stopped, will retry next check: ${e.message}`);
  } finally {
    // Every unrelated transfer read is behind us too.
    if (allHandled && scannedUntil && toIso(scannedUntil) > atomicHubState.cursor) {
      atomicHubState.cursor = toIso(scannedUntil);
    }
    for (const [key, time] of Object.entries(atomicHubState.seen)) {
      if (time < atomicHubState.cursor) delete atomicHubState.seen[key];
    }
    await persist();
  }
}

async function startDropMonitor() {
  let { processedTrxIds, lastWeekReset } = await loadDropState();
  let isFirstRun = processedTrxIds.size === 0;

  while (true) {
    try {
      const now = Date.now();
      const oneWeekAgo = now - ONE_WEEK_MS;

      const weekStart = new Date();
      weekStart.setUTCHours(0, 0, 0, 0);
      weekStart.setUTCDate(weekStart.getUTCDate() - weekStart.getUTCDay());
      const currentWeekMs = weekStart.getTime();

      if (lastWeekReset < currentWeekMs) {
        console.log(`[DROPS] Weekly reset — clearing processed trxIds (was ${processedTrxIds.size})`);
        processedTrxIds.clear();
        lastWeekReset = currentWeekMs;
        await saveDropState(processedTrxIds, lastWeekReset);
      }

      console.log(`\n=== Checking NeftyBlocks drops for ${COLLECTION_NAME} ===`);

      const afterTime = isFirstRun
        ? new Date(now - ONE_WEEK_MS).toISOString()
        : new Date(oneWeekAgo).toISOString();

      const dropClaims = await neftyDrops.getNovopangeaDrops(afterTime, isFirstRun ? 100 : 50);

      if (dropClaims.length === 0) {
        console.log('[DROPS] No new drop claims found');
      } else {
        const newClaims = dropClaims.filter(c => !processedTrxIds.has(c.trx_id));

        console.log(`[DROPS] Total fetched: ${dropClaims.length}, New: ${newClaims.length}`);

        for (const claim of newClaims) {
          console.log(`[DROPS] Processing drop #${claim.drop_id} by ${claim.claimer} — ${claim.amount_paid} (${claim.quantity || '?'} items)`);

          const embed = await createDropEmbed(claim);
          const webhookUrl = getWebhookForCategory('drops');

          if (!webhookUrl) {
            console.warn('[DROPS] No drops webhook configured, skipping');
            break;
          }

          let finalUrl = webhookUrl;
          if (!finalUrl.includes('?wait=')) finalUrl += '?wait=true';

          try {
            const r = await fetch(finalUrl, {
              method: 'POST',
              headers: { 'Content-Type': 'application/json' },
              body: JSON.stringify({ embeds: [embed] }),
            });

            if (!r.ok) {
              const text = await r.text();
              console.error(`[DROPS] Webhook failed for drop #${claim.drop_id}: ${r.status} ${text.substring(0, 200)}`);
            } else {
              console.log(`[DROPS] Webhook sent for drop #${claim.drop_id} by ${claim.claimer}`);
              processedTrxIds.add(claim.trx_id);
            }
          } catch (e) {
            console.error(`[DROPS] Webhook error for drop #${claim.drop_id}: ${e.message}`);
          }

          if (processedTrxIds.size % 10 === 0) {
            await saveDropState(processedTrxIds, lastWeekReset);
          }

          await sleep(1000);
        }
      }

      await saveDropState(processedTrxIds, lastWeekReset);
      console.log(`[DROPS] Saved ${processedTrxIds.size} processed trxIds`);

      isFirstRun = false;
    } catch (e) {
      console.error(`[DROPS] Error: ${e.message}`);
      if (e.message.includes('Status: 5') || e.message.includes('Status: 403')) {
        await sleep(120000);
      }
    }

    try {
      await checkAtomicHubDrops(() => saveDropState(processedTrxIds, lastWeekReset));
    } catch (e) {
      console.error(`[ATOMICHUB] Error: ${e.message}`);
    }

    console.log(`[DROPS] Waiting ${DROPS_CHECK_INTERVAL_MS / 1000}s before next check...`);
    await sleep(DROPS_CHECK_INTERVAL_MS);
  }
}

console.log('Starting WAX NFT Sales Monitor for novopangeaio...');
console.log(`Schema categories: ${JSON.stringify(SCHEMA_CATEGORIES)}`);
console.log(`Webhook: ${WEBHOOK_URL ? 'OK' : 'MISSING'}`);
console.log(`AtomicHub drops: ${ATOMICHUB_DROP_IDS.join(', ') || 'none'} (recipient: ${ATOMICHUB_DROP_RECIPIENT})`);
startSaleMonitor();
startDropMonitor();
