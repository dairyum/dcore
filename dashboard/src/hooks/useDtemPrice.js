import { useState, useEffect } from 'react'

const DTEM_FALLBACK = { price: 0.000333, change24: 0 }
const FETCH_INTERVAL = 60000

const GECKOTERMINAL_URL = 'https://api.geckoterminal.com/api/v2/search/pools?query=DTEM%20WAX'
const ALCOR_TOKEN_URL = 'https://alcor.exchange/api/v2/tokens/dtem-tempestgame1'
const ALCOR_POOL_URL = 'https://alcor.exchange/api/v2/swap/pools/10290'

let sharedState = null
let listeners = []
let fetchTimer = null

async function fetchGeckoTerminal() {
  const res = await fetch(GECKOTERMINAL_URL)
  const json = await res.json()
  const pool = json?.data?.find(p =>
    p.relationships?.base_token?.data?.id === 'wax_DTEM-wax-tempestgame1'
  )
  if (!pool) throw new Error('DTEM pool not found')
  const attrs = pool.attributes
  const price = parseFloat(attrs.base_token_price_usd)
  if (!price || price <= 0) throw new Error('Invalid price')
  const change = attrs.price_change_percentage?.h24
  return { price, change24: change != null ? parseFloat(change) : null }
}

async function fetchAlcor() {
  const [tokenRes, poolRes] = await Promise.all([
    fetch(ALCOR_TOKEN_URL),
    fetch(ALCOR_POOL_URL)
  ])
  const tokenData = await tokenRes.json()
  const poolData = await poolRes.json()
  const price = tokenData?.usd_price
  if (!price || price <= 0) throw new Error('Invalid Alcor price')
  const change24 = poolData?.change24 ?? null
  return { price, change24: change24 !== 0 ? change24 : null }
}

async function fetchPrice() {
  try {
    const result = await fetchGeckoTerminal()
    sharedState = { price: result.price, change24: result.change24, live: true, source: 'geckoterminal' }
    listeners.forEach(fn => fn(sharedState))
    return
  } catch {}

  try {
    const result = await fetchAlcor()
    sharedState = { price: result.price, change24: result.change24, live: true, source: 'alcor' }
    listeners.forEach(fn => fn(sharedState))
  } catch {}
}

function startFetchLoop() {
  if (fetchTimer) return
  fetchPrice()
  fetchTimer = setInterval(fetchPrice, FETCH_INTERVAL)
}

function stopFetchLoop() {
  if (fetchTimer && listeners.length === 0) {
    clearInterval(fetchTimer)
    fetchTimer = null
  }
}

export function useDtemPrice() {
  const [state, setState] = useState(sharedState ?? { price: DTEM_FALLBACK.price, change24: DTEM_FALLBACK.change24, live: false, source: 'fallback' })

  useEffect(() => {
    if (sharedState) setState(sharedState)
    listeners.push(setState)
    startFetchLoop()
    return () => {
      listeners = listeners.filter(fn => fn !== setState)
      stopFetchLoop()
    }
  }, [])

  return state
}
