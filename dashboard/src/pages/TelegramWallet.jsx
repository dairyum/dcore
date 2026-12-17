import React, { useCallback, useEffect, useState } from 'react'
import './SocialApps.css'

function telegramSDK() {
  if (window.Telegram?.WebApp) return Promise.resolve(window.Telegram.WebApp)
  return new Promise((resolve, reject) => {
    let script = document.getElementById('telegram-mini-sdk')
    const timeout = setTimeout(() => reject(new Error('Open this wallet from the Telegram bot.')), 10000)
    const loaded = () => { clearTimeout(timeout); window.Telegram?.WebApp ? resolve(window.Telegram.WebApp) : reject(new Error('Telegram could not be loaded.')) }
    if (!script) {
      script = document.createElement('script'); script.id = 'telegram-mini-sdk'
      script.src = 'https://telegram.org/js/telegram-web-app.js'; script.async = true
      script.addEventListener('load', loaded, { once: true })
      script.addEventListener('error', () => { clearTimeout(timeout); reject(new Error('Telegram could not be loaded. Reopen this wallet.')) }, { once: true })
      document.head.appendChild(script)
    } else if (window.Telegram?.WebApp) loaded()
    else script.addEventListener('load', loaded, { once: true })
  })
}
const number = (value, digits = 8) => Number(value || 0).toLocaleString('en-US', { maximumFractionDigits: Math.min(20, digits) })
const usd = value => Number(value || 0).toLocaleString('en-US', { style: 'currency', currency: 'USD' })

export default function TelegramWallet() {
  const [data, setData] = useState(null)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(true)
  const load = useCallback(async signal => {
    setBusy(true); setError('')
    try {
      const app = await telegramSDK(); app.ready(); app.expand()
      if (!app.initData) throw new Error('Open Wallet & stats from the DCORE Telegram bot.')
      const response = await fetch('/api/telegram/wallet', { method: 'POST', signal,
        headers: { 'Content-Type': 'application/json' }, credentials: 'omit', cache: 'no-store',
        body: JSON.stringify({ init_data: app.initData }) })
      const result = await response.json()
      if (!response.ok) throw new Error(result.error || 'Your wallet could not be loaded.')
      if (!signal?.aborted) setData(result)
    } catch (err) { if (!signal?.aborted) setError(err.message) }
    finally { if (!signal?.aborted) setBusy(false) }
  }, [])
  useEffect(() => { const controller = new AbortController(); load(controller.signal); return () => controller.abort() }, [load])
  return <main className="tg-wallet">
    <header className="tg-top"><img src="/logo.png" alt="DCORE" /><div><strong>Your DCORE wallet</strong><small>Telegram</small></div>
      <button disabled={busy} onClick={() => load()} aria-label="Refresh wallet">{busy ? 'Loading…' : 'Refresh'}</button></header>
    {error && <section className="tg-notice" role="alert"><h1>Let’s open your wallet</h1><p>{error}</p><button onClick={() => load()}>Try again</button></section>}
    {!data && busy && <p role="status" className="tg-loading">Connecting to your wallet…</p>}
    {data && <>
      <section className="tg-hero"><p>Welcome back, {data.user.name}</p><h1>{usd(data.total_usd)}</h1><span>Estimated portfolio value</span><img src="/logo.png" alt="" /></section>
      <section className="tg-level" aria-label="Level progress"><div><strong>Level {data.level}</strong><span>{number(data.xp, 0)} / {number(data.next_level_xp, 0)} XP</span></div>
        <progress value={Math.min(data.xp, data.next_level_xp)} max={data.next_level_xp} aria-label="Experience toward next level" />
        <div className="tg-stats"><p><strong>{number(data.mining.blocks, 0)}</strong>Blocks mined</p><p><strong>{number(data.mining.streak, 0)}</strong>Day streak</p></div></section>
      <section className="tg-assets"><h2>Your tokens <span>{data.balances.length}</span></h2>
        {data.balances.length ? <ul>{data.balances.map(row => <li key={`${row.network}:${row.symbol}`}><span className="tg-coin" aria-hidden="true">{row.symbol.slice(0, 2)}</span><div><strong>{row.symbol}</strong><small>{row.network}</small></div><div className="tg-amount"><strong>{number(row.amount, row.precision)}</strong><small>{usd(row.usd)}</small></div></li>)}</ul> : <p>No tokens yet. Use /mine in the bot to get started.</p>}
      </section>
      <section className="tg-history"><h2>Recent activity</h2>{data.history.length ? <ul>{data.history.map((row, index) => <li key={index}><div><strong>{row.type || 'Transfer'}</strong><small>{row.status || 'Recorded'}</small></div><span>{number(row.amount)} {row.token}</span></li>)}</ul> : <p>Your transactions will appear here.</p>}</section>
      <footer>For deposits and transfers, use the DCORE bot commands. Your wallet is shared with your linked accounts.</footer>
    </>}
  </main>
}
