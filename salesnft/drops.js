const fetch = require('cross-fetch');

const HYPERION_ENDPOINTS = [
  'https://api.waxsweden.org',
  'https://api.wax.alohaeos.com',
  'https://wax.api.eosnation.io',
  'https://wax.greymass.com',
];

class NeftyDrops {
  constructor() {
    this._endpoints = HYPERION_ENDPOINTS;
    this._currentIdx = 0;
    this._failCount = 0;
    this._lastFailTime = 0;
    this._circuitOpen = false;
    this._circuitResetMs = 30000;
  }

  get baseUrl() { return this._endpoints[this._currentIdx]; }

  isCircuitOpen() {
    if (!this._circuitOpen) return false;
    if (Date.now() - this._lastFailTime > this._circuitResetMs) {
      this._circuitOpen = false;
      this._failCount = 0;
      return false;
    }
    return true;
  }

  recordFailure() {
    this._failCount++;
    this._lastFailTime = Date.now();
    if (this._failCount >= 5) {
      this._circuitOpen = true;
      console.log(`[DROPS-CIRCUIT] Opened! Retry in ${this._circuitResetMs / 1000}s`);
    }
  }

  recordSuccess() {
    this._failCount = 0;
    this._circuitOpen = false;
  }

  tryNextEndpoint() {
    this._currentIdx = (this._currentIdx + 1) % this._endpoints.length;
    console.log(`[DROPS-API] Switching to: ${this.baseUrl}`);
  }

  async fetchFromHyperion(path, maxRetries = HYPERION_ENDPOINTS.length * 2, options = {}) {
    let lastError;
    let consecutiveFails = 0;
    for (let attempt = 0; attempt < maxRetries; attempt++) {
      try {
        if (this.isCircuitOpen()) {
          this.tryNextEndpoint();
          consecutiveFails = 0;
        }
        const url = `${this.baseUrl}${path}`;
        const r = await fetch(url, {
          ...options,
          headers: { 'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36', ...(options.headers || {}) },
          signal: AbortSignal.timeout(15000),
        });
        if (!r.ok) {
          const text = await r.text();
          throw new Error(`HTTP ${r.status}: ${text.substring(0, 200)}`);
        }
        const json = await r.json();
        this.recordSuccess();
        return json;
      } catch (e) {
        lastError = e;
        console.error(`[DROPS-RETRY] Attempt ${attempt + 1}/${maxRetries} on ${this.baseUrl}: ${e.message?.substring(0, 100)}`);
        this.recordFailure();
        consecutiveFails++;
        if (consecutiveFails >= 2) {
          this.tryNextEndpoint();
          consecutiveFails = 0;
        }
        await new Promise(r => setTimeout(r, 1000));
      }
    }
    throw lastError;
  }

  async getPayoutTransfers(afterTime, skip = 0, limit = 50) {
    const after = typeof afterTime === 'string' ? afterTime : new Date(afterTime).toISOString();
    const path = `/v2/history/get_actions?account=novo.gm&filter=eosio.token:transfer&limit=${limit}&skip=${skip}&after=${after}`;
    console.log('[DROPS-API]', path.substring(0, 150));
    return this.fetchFromHyperion(path);
  }

  async getTransaction(trxId) {
    const path = `/v2/history/get_transaction?id=${trxId}`;
    console.log('[DROPS-API]', path);
    return this.fetchFromHyperion(path);
  }

  async getNovopangeaDrops(afterTime, maxActions = 100) {
    const allPayouts = [];
    let skip = 0;
    let hasMore = true;

    while (hasMore && allPayouts.length < maxActions) {
      const data = await this.getPayoutTransfers(afterTime, skip, 50);
      const actions = data.actions || [];

      if (actions.length === 0) {
        hasMore = false;
        break;
      }

      for (const action of actions) {
        const actData = action.act?.data || {};
        if (actData.from === 'neftyblocksd' && (actData.memo || '').includes('NB Drop Payout')) {
          const dropIdMatch = actData.memo.match(/ID #(\d+)/);
          allPayouts.push({
            drop_id: dropIdMatch ? dropIdMatch[1] : null,
            payout_amount: actData.quantity || actData.amount + ' WAX',
            trx_id: action.trx_id,
            timestamp: action.timestamp,
            global_action_seq: action.global_action_seq,
          });
        }
      }

      skip += actions.length;
      if (actions.length < 50) hasMore = false;
    }

    const dropClaims = [];
    const checkedTrxIds = new Set();

    for (const payout of allPayouts) {
      if (checkedTrxIds.has(payout.trx_id)) {
        dropClaims.push({ ...payout, duplicate: true });
        continue;
      }
      checkedTrxIds.add(payout.trx_id);

      try {
        const txData = await this.getTransaction(payout.trx_id);
        const txActions = txData.actions || [];

        const logclaim = txActions.find(a =>
          a.act?.account === 'neftyblocksd' && a.act?.name === 'logclaim'
        );

        const novoMints = txActions.filter(a =>
          a.act?.account === 'atomicassets' &&
          a.act?.name === 'logmint' &&
          a.act?.data?.collection_name === 'novopangeaio'
        );

        if (novoMints.length === 0) {
          console.log(`[DROPS] TX ${payout.trx_id?.substring(0, 16)} has payout but no novo mints, skipping`);
          continue;
        }

        const buyerTransfer = txActions.find(a =>
          a.act?.account === 'eosio.token' &&
          a.act?.name === 'transfer' &&
          a.act?.data?.to === 'neftyblocksd' &&
          (a.act?.data?.memo || '').includes('deposit')
        );

        const feeTransfer = txActions.find(a =>
          a.act?.account === 'eosio.token' &&
          a.act?.name === 'transfer' &&
          (a.act?.data?.memo || '').includes('NB Drop Fee')
        );

        const mints = novoMints.map(m => ({
          asset_id: m.act.data.asset_id,
          schema_name: m.act.data.schema_name,
          template_id: m.act.data.template_id,
          new_asset_owner: m.act.data.new_asset_owner,
        }));

        dropClaims.push({
          drop_id: payout.drop_id || logclaim?.act?.data?.drop_id,
          claimer: logclaim?.act?.data?.claimer || mints[0]?.new_asset_owner || 'unknown',
          amount_paid: logclaim?.act?.data?.amount_paid || buyerTransfer?.act?.data?.quantity || '0 WAX',
          quantity: logclaim?.act?.data?.quantity || mints.length,
          trx_id: payout.trx_id,
          timestamp: payout.timestamp,
          global_action_seq: payout.global_action_seq,
          payout_amount: payout.payout_amount,
          fee_amount: feeTransfer?.act?.data?.quantity || null,
          mints,
        });
      } catch (e) {
        console.error(`[DROPS] Failed to get tx ${payout.trx_id?.substring(0, 16)}: ${e.message}`);
      }
    }

    return dropClaims;
  }

  // ---------------------------------------------------------------------------
  // AtomicHub drops (contract atomicdropsx)
  // Every purchase pays the drop's price recipient with the memo
  // "AtomicDrops sale, drop id: <id>", so we watch those transfers and read
  // the transaction for the buyer, quantity, amount paid and minted NFTs.
  // ---------------------------------------------------------------------------

  // Sale payouts for the given drop IDs, oldest first, at or after `afterIso`.
  // `scannedUntil` is the timestamp of the last action read (sale or not), so
  // the caller can move its cursor past unrelated transfers too.
  async getAtomicHubPayouts(recipient, dropIds, afterIso, maxPages = 10) {
    const wanted = new Set(dropIds.map(String));
    const payouts = [];
    let scannedUntil = null;
    let skip = 0;

    for (let page = 0; page < maxPages; page++) {
      const path = `/v2/history/get_actions?account=${recipient}&filter=eosio.token:transfer&sort=asc&limit=50&skip=${skip}&after=${afterIso}`;
      console.log('[ATOMICHUB-API]', path.substring(0, 150));
      const data = await this.fetchFromHyperion(path);
      const actions = data.actions || [];

      for (const action of actions) {
        scannedUntil = action.timestamp;
        const d = action.act?.data || {};
        const match = (d.memo || '').match(/^AtomicDrops sale, drop id: (\d+)/);
        if (d.from !== 'atomicdropsx' || d.to !== recipient || !match || !wanted.has(match[1])) continue;
        payouts.push({
          key: `${action.trx_id}:${match[1]}`,
          drop_id: match[1],
          payout_amount: d.quantity,
          trx_id: action.trx_id,
          timestamp: action.timestamp,
        });
      }

      skip += actions.length;
      if (actions.length < 50) break;
    }

    // Hyperion may list one action per notified account: keep each sale once.
    const unique = [...new Map(payouts.map(p => [p.key, p])).values()];
    return { payouts: unique, scannedUntil };
  }

  async getAtomicHubClaim(payout) {
    const txData = await this.getTransaction(payout.trx_id);
    const acts = txData.actions || [];

    const claims = acts.filter(a =>
      a.act?.account === 'atomicdropsx' && /^claimdrop/.test(a.act?.name || '')
    );
    const claim = claims.find(a => String(a.act.data?.drop_id) === payout.drop_id)?.act.data;
    if (!claim) {
      console.log(`[ATOMICHUB] TX ${payout.trx_id.substring(0, 16)} has a payout but no claim for drop ${payout.drop_id}, skipping`);
      return null;
    }

    const mints = [...new Map(acts
      .filter(a =>
        a.act?.account === 'atomicassets' &&
        a.act?.name === 'logmint' &&
        a.act?.data?.authorized_minter === 'atomicdropsx' &&
        a.act?.data?.new_asset_owner === claim.claimer)
      .map(a => [a.act.data.asset_id, {
        asset_id: a.act.data.asset_id,
        collection_name: a.act.data.collection_name,
        schema_name: a.act.data.schema_name,
        template_id: a.act.data.template_id,
        new_asset_owner: a.act.data.new_asset_owner,
      }])).values()];

    // The buyer's deposit is the full price including AtomicHub's fee. When it
    // isn't in this transaction (paid from an earlier balance, or several drops
    // claimed at once), rebuild it from the payout, which is the price minus
    // the 2% drop fee.
    const deposit = claims.length === 1 && acts.find(a =>
      a.act?.account === 'eosio.token' &&
      a.act?.name === 'transfer' &&
      a.act?.data?.from === claim.claimer &&
      a.act?.data?.to === 'atomicdropsx'
    );
    const amountPaid = deposit
      ? deposit.act.data.quantity
      : `${(parseFloat(payout.payout_amount) / 0.98).toFixed(8)} WAX`;

    // Price the drop used: WAX/USD median from the delphi oracle, 4 decimals.
    const median = Number(claim.intended_delphi_median) || 0;

    return {
      source: 'atomichub',
      drop_id: payout.drop_id,
      drop_name: await this.getAtomicHubDropName(payout.drop_id),
      collection_name: mints[0]?.collection_name || null,
      claimer: claim.claimer,
      quantity: Number(claim.claim_amount) || mints.length || 1,
      amount_paid: amountPaid,
      usd_per_wax: median > 0 ? median / 10000 : null,
      trx_id: payout.trx_id,
      timestamp: payout.timestamp,
      mints,
    };
  }

  async getAtomicHubDropName(dropId) {
    if (!this._dropNames) this._dropNames = new Map();
    if (this._dropNames.has(dropId)) return this._dropNames.get(dropId);
    try {
      const data = await this.fetchFromHyperion('/v1/chain/get_table_rows', 2, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          json: true, code: 'atomicdropsx', scope: 'atomicdropsx', table: 'drops',
          lower_bound: dropId, upper_bound: dropId, limit: 1,
        }),
      });
      const name = JSON.parse(data.rows?.[0]?.display_data || '{}').name || null;
      this._dropNames.set(dropId, name);
      return name;
    } catch (e) {
      console.error(`[ATOMICHUB] Drop name lookup failed for #${dropId}: ${e.message}`);
      return null;
    }
  }
}

module.exports.neftyDrops = new NeftyDrops();
