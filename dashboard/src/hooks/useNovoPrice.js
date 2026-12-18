import { useState, useEffect } from 'react'

const FETCH_INTERVAL = 60000
const GECKOTERMINAL_URL = 'https://api.geckoterminal.com/api/v2/networks/wax/tokens/NOVO-wax-tokens.novo/pools'
const ALCOR_TOKEN_URL = 'https://wax.alcor.exchange/api/v2/tokens/novo-tokens.novo'

let sharedState = null
let listeners = []
let fetchTimer = null

async function fetchGeckoTerminal() {
  const res = await fetch(GECKOTERMINAL_URL)
  const json = await res.json()
  const pool = json?.data?.find(p =>
    p.relationships?.base_token?.data?.id === 'wax_NOVO-wax-tokens.novo'
  )
  if (!pool) throw new Error('NOVO pool not found')
  const attrs = pool.attributes
  return quote(attrs.base_token_price_usd, attrs.price_change_percentage?.h24)
}

async function fetchAlcor() {
  const response = await fetch(ALCOR_TOKEN_URL)
  if (!response.ok) throw new Error('Alcor unavailable')
  const token = await response.json()
  return quote(token.usd_price, token.change24)
}

function quote(value, change) {
  const price = Number(value)
  if (!Number.isFinite(price) || price <= 0) throw new Error('Invalid NOVO price')
  return { price, change24: change != null && Number.isFinite(Number(change)) ? Number(change) : null }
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
  } catch {
    sharedState = { price: null, change24: null, live: false }
    listeners.forEach(fn => fn(sharedState))
  }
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

export function useNovoPrice() {
  const [state, setState] = useState(sharedState ?? { price: null, change24: null, live: false, source: 'fallback' })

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
