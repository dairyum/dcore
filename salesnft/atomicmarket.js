const fetch = require('cross-fetch');

const API_ENDPOINTS = [
  'https://wax.api.atomicassets.io',
  'https://wax.eosusa.io',
  'https://atomic-wax-mainnet.wecan.dev',
  'https://api.atomichub.io',
  'https://atomic.api.ledgerwise.io',
];

class AtomicMarket {
  constructor(baseUrl = API_ENDPOINTS[0]) {
    this._baseUrl = baseUrl;
    this._endpoints = API_ENDPOINTS;
    this._currentEndpointIndex = 0;
    this._failureCount = 0;
    this._lastFailureTime = 0;
    this._circuitOpen = false;
    this._circuitResetTime = 30000;

    if (!this._baseUrl.startsWith('http://') && !this._baseUrl.startsWith('https://')) {
      throw new Error(`Invalid baseUrl: ${baseUrl}`);
    }
  }

  get baseUrl() { return this._baseUrl; }

  isCircuitOpen() {
    if (!this._circuitOpen) return false;
    if (Date.now() - this._lastFailureTime > this._circuitResetTime) {
      console.log('[CIRCUIT] Circuit half-open');
      this._circuitOpen = false;
      this._failureCount = 0;
      return false;
    }
    return true;
  }

  recordFailure() {
    this._failureCount++;
    this._lastFailureTime = Date.now();
    if (this._failureCount >= 5) {
      this._circuitOpen = true;
      console.log(`[CIRCUIT] Opened! Retry in ${this._circuitResetTime / 1000}s`);
    }
  }

  recordSuccess() {
    this._failureCount = 0;
    this._circuitOpen = false;
  }

  tryNextEndpoint() {
    this._currentEndpointIndex = (this._currentEndpointIndex + 1) % this._endpoints.length;
    this._baseUrl = this._endpoints[this._currentEndpointIndex];
    console.log(`[API] Switching to: ${this._baseUrl}`);
  }

  async withRetry(operation, maxRetries = API_ENDPOINTS.length * 2) {
    let lastError;
    let consecutiveEndpointFails = 0;
    for (let attempt = 0; attempt < maxRetries; attempt++) {
      try {
        if (this.isCircuitOpen()) {
          this.tryNextEndpoint();
          consecutiveEndpointFails = 0;
        }
        return await operation();
      } catch (e) {
        lastError = e;
        const isRetryable = e.message?.includes('ETIMEDOUT') || e.message?.includes('ECONNREFUSED')
          || e.message?.includes('ENOTFOUND') || e.message?.includes('network')
          || e.message?.includes('HTTP error') || e.message?.includes('503')
          || e.message?.includes('502') || e.message?.includes('429')
          || e.code === 'ETIMEDOUT' || e.code === 'ENOTFOUND';
        if (!isRetryable) throw e;
        console.error(`[RETRY] Attempt ${attempt + 1}/${maxRetries} failed on ${this._baseUrl}: ${e.message}`);
        this.recordFailure();
        consecutiveEndpointFails++;
        if (consecutiveEndpointFails >= 2) {
          this.tryNextEndpoint();
          consecutiveEndpointFails = 0;
        }
        await new Promise(r => setTimeout(r, 1000));
      }
    }
    throw lastError;
  }

  async getSales(params = {}) {
    return this.withRetry(async () => {
      const query = new URLSearchParams(params).toString();
      const url = `${this._baseUrl}/atomicmarket/v1/sales?${query}`;
      console.log('[API]', url);

      const response = await fetch(url, {
        headers: {
          'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36',
          'Accept': 'application/json',
        },
      });

      const text = await response.text();
      if (!response.ok) {
        throw new Error(`HTTP error! Status: ${response.status}, Body: ${text.substring(0, 200)}`);
      }

      const json = JSON.parse(text);
      if (!json.data) throw new Error('No data in API response');
      this.recordSuccess();
      return json;
    });
  }

  async getSale(saleId) {
    return this.withRetry(async () => {
      const url = `${this._baseUrl}/atomicmarket/v1/sales/${saleId}`;
      console.log('[API]', url);

      const response = await fetch(url, {
        headers: {
          'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36',
          'Accept': 'application/json',
        },
      });

      const text = await response.text();
      if (!response.ok) {
        throw new Error(`HTTP error! Status: ${response.status}, Body: ${text.substring(0, 200)}`);
      }

      const json = JSON.parse(text);
      this.recordSuccess();
      return json;
    });
  }
}

module.exports.atomicmarket = new AtomicMarket();
