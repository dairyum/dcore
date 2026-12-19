import { useEffect, useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import { useAuth } from '../hooks/AuthContext'
import { useApi } from '../hooks/useApi'
import './NFTMarket.css'

async function order(action, payload) {
  const response = await fetch('/api/nft-market/' + action, {
    method: 'POST', credentials: 'same-origin',
    headers: { 'Content-Type': 'application/json', 'X-DCORE-Market': '1' },
    body: JSON.stringify(payload),
  })
  const result = await response.json()
  if (!response.ok) return { error: result.error || 'Market unavailable.' }
  return result
}

function Artwork({ item }) {
  const [missing, setMissing] = useState(false)
  return <div className="market-image">
    {item.img && !missing
      ? <img src={item.img} alt={item.name} loading="lazy" referrerPolicy="no-referrer" onError={() => setMissing(true)} />
      : <span>Image unavailable</span>}
  </div>
}

function Checkout({ listing, close, refresh }) {
  const dialog = useRef(null)
  const sending = useRef(false)
  const [review, setReview] = useState(null)
  const [result, setResult] = useState(null)
  const [busy, setBusy] = useState(false)
  const [uncertain, setUncertain] = useState(false)

  useEffect(() => {
    let active = true
    const modal = dialog.current
    modal.showModal()
    order('review', { listing_id: listing.listing_id })
      .then(data => { if (active) setReview(data) })
      .catch(() => { if (active) setReview({ error: 'Could not check this listing. Please try again.' }) })
    return () => { active = false; modal.close() }
  }, [listing])

  async function buy() {
    if (sending.current || !review?.quote || result) return
    sending.current = true
    setBusy(true)
    try {
      const receipt = await order('buy', { quote: review.quote })
      setResult(receipt)
      refresh()
    } catch {
      setUncertain(true)
    } finally {
      sending.current = false
      setBusy(false)
    }
  }

  const item = review?.item || listing
  const error = result?.error || review?.error
  return <dialog ref={dialog} className="market-dialog" aria-labelledby="market-review-title"
    onCancel={event => { event.preventDefault(); if (!sending.current) close() }}>
    <h2 id="market-review-title">{result?.receipt ? 'Purchase complete' : 'Review purchase'}</h2>
    <Artwork item={item} />
    <h3>{item.name}</h3>
    <p>{item.collection_name} · Asset #{item.asset_id}</p>
    {result?.receipt ? <>
      <p role="status">Paid {item.price} {item.currency}. Your NFT is now in your DCORE inventory.</p>
      <p>Receipt</p><code>{result.receipt}</code>
      <Link className="orbit-primary" to="/nfts">View my NFTs →</Link>
    </> : error ? <p role="alert">{error}</p> : !review ? <p role="status">Checking availability…</p> : <>
      <p>DCORE balance · {review.balance} {item.currency}</p>
      <strong>Total · {item.price} {item.currency}</strong>
      <p>Payment uses your DCORE balance. This transfers the NFT internally, without a withdrawal to WAX. Confirm within two minutes.</p>
      {uncertain && <p role="alert">Connection interrupted. Check your inventory or retry this same confirmation.</p>}
      {review.balance < item.price
        ? <p role="alert">Insufficient balance.</p>
        : <button className="orbit-primary" disabled={busy} onClick={buy}>
          {busy ? 'Processing…' : uncertain ? 'Retry confirmation' : 'Confirm purchase'}
        </button>}
    </>}
    <button className="orbit-secondary" disabled={busy} onClick={close}>{result || error ? 'Close' : 'Cancel'}</button>
  </dialog>
}

export default function NFTMarket() {
  const { authenticated, loading: authLoading } = useAuth()
  const [filters, setFilters] = useState({ q: '', token: '', sort: 'new', page: 1 })
  const [selected, setSelected] = useState(null)
  const [draft, setDraft] = useState('')
  const [currency, setCurrency] = useState('')
  const { data, loading, error, refetch } = useApi('/api/nft-market?' + new URLSearchParams(filters), { interval: 30000 })
  const pages = Math.max(1, Math.ceil((data?.total || 0) / (data?.page_size || 16)))
  useEffect(() => {
    if (data && !loading && !error && data.page === filters.page && filters.page > pages) {
      setFilters(current => ({ ...current, page: pages }))
    }
  }, [filters.page, pages, data, loading, error])
  function apply(event) {
    event.preventDefault()
    setFilters({ ...filters, q: draft.trim(), token: currency.trim().toUpperCase(), page: 1 })
  }
  return <div className="market-page">
    <div className="market-intro">
      <div><h1>NFT market</h1><p>Discover active listings from the DCORE community.</p></div>
      <Link className="orbit-secondary" to="/nfts">My NFTs →</Link>
    </div>
    <form className="market-filters" onSubmit={apply}>
      <input type="search" aria-label="Search listings" placeholder="Name, collection, rarity or ID" value={draft} maxLength={80} onChange={e => setDraft(e.target.value)} />
      <input aria-label="Payment token" placeholder="Token (e.g. NOVO)" value={currency} maxLength={12} onChange={e => setCurrency(e.target.value)} />
      <select aria-label="Sort listings" value={filters.sort} onChange={e => setFilters({...filters, sort:e.target.value, page:1})}>
        <option value="new">Newest</option><option value="low">Price ↑</option><option value="high">Price ↓</option>
      </select>
      <button className="orbit-primary">Search</button>
    </form>
    {filters.sort !== 'new' && !filters.token && <p>Sorted by token amount. Filter by token to compare prices in the same currency.</p>}
    <div className="market-intro">
      <span aria-live="polite">{loading ? 'Loading…' : error ? 'Listings unavailable' : data?.total + ' active listings'}</span>
      <button className="orbit-secondary" onClick={refetch}>Refresh</button>
    </div>
    {error ? <p role="alert">Could not load the market. Please refresh.</p> : !loading && <>
      {!data?.items?.length && <p>No active listings found. List an NFT with /nft sell in Discord.</p>}
      <div className="market-cards">
        {data?.items?.map(item => <article key={item.listing_id}>
          <Artwork item={item} />
          <div>
            <p>{item.collection_name}{item.rarity ? ' · ' + item.rarity : ''}</p>
            <h2>{item.name}</h2>
            <p>Asset #{item.asset_id}</p>
            <strong>{item.price} {item.currency}</strong>
            {item.expires_at && <p>Expires <time dateTime={item.expires_at}>{new Date(item.expires_at).toLocaleString()}</time></p>}
            {authenticated
              ? <button className="orbit-primary" onClick={() => setSelected(item)}>Buy NFT</button>
              : !authLoading && <a className="orbit-secondary" href="/auth/discord?next=market">Sign in to buy</a>}
          </div>
        </article>)}
      </div>
      {pages > 1 && <div className="market-intro">
        <button className="orbit-secondary" disabled={filters.page <= 1} onClick={() => setFilters({...filters,page:filters.page-1})}>Previous</button>
        <span>{filters.page} / {pages}</span>
        <button className="orbit-secondary" disabled={filters.page >= pages} onClick={() => setFilters({...filters,page:filters.page+1})}>Next</button>
      </div>}
    </>}
    {selected && authenticated && <Checkout listing={selected} close={() => { setSelected(null); refetch() }} refresh={refetch} />}
  </div>
}
