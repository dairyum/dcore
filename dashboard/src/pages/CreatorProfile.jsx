import { useState } from 'react'
import { Link, useParams, useSearchParams } from 'react-router-dom'
import { SUPPORT_SERVER } from '../data/config'
import { useApi } from '../hooks/useApi'
import './CreatorProfile.css'

function Listing({ item }) {
  const [copied, setCopied] = useState(false)
  const [imageError, setImageError] = useState(false)
  const available = /^[0-9]{1,20}$/.test(item.asset_id) && item.price != null && item.token
  const command = `/nft buy ${item.asset_id}`
  return (
    <article className="creator-listing">
      <div className="creator-art">
        {item.image && !imageError
          ? <img src={item.image} alt="" loading="lazy" referrerPolicy="no-referrer" onError={() => setImageError(true)} />
          : <i className="fas fa-image" aria-hidden="true" />}
      </div>
      <div className="creator-listing-body">
        <p className="creator-muted">{item.collection_name}{item.mint && ` · Mint #${item.mint}`}</p>
        <h3>{item.name}</h3>
        {available && <>
          <p className="creator-price">{item.price.toLocaleString(undefined, { maximumFractionDigits: 20 })} {item.token}</p>
          <code>{command}</code>
          <div className="creator-listing-actions">
            <a href={SUPPORT_SERVER} target="_blank" rel="noopener noreferrer">Buy in Discord <span aria-hidden="true">↗</span></a>
            <button type="button" onClick={async () => {
              try {
                await navigator.clipboard.writeText(command)
                setCopied(true)
              } catch {
                setCopied(false)
              }
            }}>{copied ? 'Copied' : 'Copy command'}</button>
          </div>
        </>}
      </div>
    </article>
  )
}

function CreatorContent({ creatorId, page, collection, changeCatalog }) {
  const query = new URLSearchParams({ page })
  if (collection) query.set('collection', collection)
  const { data, loading, error, refetch } = useApi(`/api/creators/${encodeURIComponent(creatorId)}?${query}`)
  if (loading) return <p role="status" className="creator-state">Loading creator profile…</p>
  if (error || !data) return (
    <section className="creator-state">
      <h1>{error === '404' ? 'Creator page unavailable' : 'Could not load this creator'}</h1>
      <p>{error === '404' ? 'This creator has not published their profile or has made it private.' : 'Try loading the page again.'}</p>
      {error === '404' ? <Link to="/nfts">Back to NFTs</Link> : <button type="button" onClick={refetch}>Try again</button>}
    </section>
  )

  const { creator, collections, listings, raffles, has_more: hasMore } = data
  return (
    <>
      <header className="creator-header">
        {creator.avatar ? <img src={creator.avatar} alt="" referrerPolicy="no-referrer" />
          : <span className="creator-avatar-fallback" aria-hidden="true">{creator.name.slice(0, 1)}</span>}
        <div>
          <p className="creator-muted">DCORE creator</p>
          <h1>{creator.name}</h1>
          <p className="creator-muted">Explore this creator’s WAX NFT listings and open raffles.</p>
        </div>
        <a className="btn-primary creator-discord" href={SUPPORT_SERVER} target="_blank" rel="noopener noreferrer">
          <i className="fab fa-discord" aria-hidden="true" /> Open DCORE in Discord
        </a>
      </header>

      <div className="creator-workspace">
        <section aria-labelledby="creator-catalog">
          <div className="creator-section-head">
            <h2 id="creator-catalog">Store</h2>
            <div className="creator-filter">
              <label htmlFor="creator-collection-filter">Collection</label>
              <select id="creator-collection-filter" value={collection} onChange={event => changeCatalog(1, event.target.value)}>
                <option value="">All collections</option>
                {collections.map(item => <option key={item.id} value={item.id}>{item.name} ({item.count})</option>)}
              </select>
            </div>
          </div>
          {listings.length ? <div className="creator-grid">
            {listings.map(item => <Listing key={item.asset_id} item={item} />)}
          </div> : <p className="creator-empty">No active listings here right now.</p>}
          {(page > 1 || hasMore) && <nav className="creator-pagination" aria-label="Catalog pages">
            <button type="button" disabled={page <= 1} onClick={() => changeCatalog(page - 1, collection)}>Previous</button>
            <span>Page {page}</span>
            <button type="button" disabled={!hasMore || page >= 500} onClick={() => changeCatalog(page + 1, collection)}>Next</button>
          </nav>}
        </section>
        <aside className="creator-sidebar">
          <section aria-labelledby="creator-collections">
            <h2 id="creator-collections">Collections</h2>
            {collections.length ? <ul className="creator-collections">
              {collections.map(item => <li key={item.id}>
                <button type="button" aria-pressed={collection === item.id}
                  onClick={() => changeCatalog(1, collection === item.id ? '' : item.id)}>
                  <span>{item.name}</span><span>{item.count}</span>
                </button>
              </li>)}
            </ul> : <p className="creator-muted">No collections with active listings.</p>}
          </section>
          <section aria-labelledby="creator-raffles">
            <h2 id="creator-raffles">Open raffles</h2>
            {raffles.length ? <ul className="creator-raffles">
              {raffles.map(raffle => <li key={raffle.url}>
                <strong>{raffle.prizes.slice(0, 3).join(', ') || 'NFT raffle'}</strong>
                {raffle.prizes.length > 3 && <p className="creator-muted">+{raffle.prizes.length - 3} more prizes</p>}
                <p className="creator-muted">{raffle.winners} {raffle.winners === 1 ? 'winner' : 'winners'}{raffle.role_required ? ' · Role required' : ''}</p>
                <p className="creator-muted">Closes <time dateTime={raffle.closes}>{new Date(raffle.closes).toLocaleString()}</time></p>
                <a href={raffle.url} target="_blank" rel="noopener noreferrer">Open raffle in Discord <span aria-hidden="true">↗</span></a>
              </li>)}
            </ul> : <p className="creator-muted">No public raffles open right now.</p>}
          </section>
        </aside>
      </div>
    </>
  )
}

export default function CreatorProfile() {
  const { creatorId } = useParams()
  const [params, setParams] = useSearchParams()
  const page = Math.min(500, Math.max(1, Number.parseInt(params.get('page'), 10) || 1))
  const collection = params.get('collection') || ''
  function changeCatalog(nextPage, nextCollection) {
    const next = new URLSearchParams()
    if (nextPage > 1) next.set('page', nextPage)
    if (nextCollection) next.set('collection', nextCollection)
    setParams(next, { preventScrollReset: true })
  }
  return <div className="creator-page">
    <CreatorContent key={`${creatorId}:${page}:${collection}`} creatorId={creatorId} page={page}
      collection={collection} changeCatalog={changeCatalog} />
  </div>
}
