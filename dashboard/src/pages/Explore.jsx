import { useState, useEffect, useCallback } from 'react'
import { useParams, useNavigate, useLocation, Link } from 'react-router-dom'
import { useApi } from '../hooks/useApi'
import { useRealtimeEvents } from '../hooks/useRealtimeEvents'

const ZERO_HASH = '0'.repeat(64)

function truncateHash(h, left = 10, right = 6) {
  if (!h || h.length <= left + right + 3) return String(h || '')
  return `${String(h).slice(0, left)}…${String(h).slice(-right)}`
}

function formatTimestamp(ts) {
  if (!ts) return '—'
  try {
    const d = new Date(ts)
    if (isNaN(d.getTime())) return String(ts)
    return d.toLocaleString('en-US', { dateStyle: 'medium', timeStyle: 'medium' })
  } catch { return String(ts) }
}

function timeAgo(ts) {
  if (!ts) return ''
  try {
    const d = new Date(ts)
    if (isNaN(d.getTime())) return ''
    const sec = Math.floor((Date.now() - d.getTime()) / 1000)
    if (sec < 60) return `${sec}s ago`
    if (sec < 3600) return `${Math.floor(sec / 60)}m ago`
    if (sec < 86400) return `${Math.floor(sec / 3600)}h ago`
    return `${Math.floor(sec / 86400)}d ago`
  } catch { return '' }
}

const TX_TYPE_CONFIG = {
  mine:     { label: 'MINE',     icon: 'fa-hammer',            color: 'mine' },
  faucet:   { label: 'FAUCET',   icon: 'fa-droplet',           color: 'faucet' },
  vote:     { label: 'VOTE',     icon: 'fa-thumbs-up',         color: 'vote' },
  tip:      { label: 'TIP',      icon: 'fa-hand-holding-dollar', color: 'tip' },
  tipa:     { label: 'TIP+',     icon: 'fa-user-secret',       color: 'tipa' },
  tiprain:  { label: 'RAIN',     icon: 'fa-cloud-rain',        color: 'tiprain' },
  upgrade:  { label: 'UPGRADE',  icon: 'fa-arrow-up',          color: 'upgrade' },
  boost:    { label: 'BOOST',    icon: 'fa-rocket',            color: 'boost' },
  compensate: { label: 'COMP',   icon: 'fa-gift',              color: 'compensate' },
}

function TxTypeBadge({ type }) {
  const cfg = TX_TYPE_CONFIG[type] || { label: (type || 'UNKNOWN').toUpperCase(), icon: 'fa-question', color: 'unknown' }
  return <span className={`tx-badge ${cfg.color}`}><i className={`fas ${cfg.icon}`} /> {cfg.label}</span>
}

function CopyButton({ text }) {
  const [copied, setCopied] = useState(false)
  const copy = () => {
    navigator.clipboard.writeText(String(text || '')).then(() => {
      setCopied(true)
      setTimeout(() => setCopied(false), 1500)
    })
  }
  return (
    <button className="copy-btn" onClick={copy} title="Copy">
      <i className={`fas ${copied ? 'fa-check' : 'fa-copy'}`} style={{ color: copied ? 'var(--emerald)' : 'var(--text-dim)' }} />
    </button>
  )
}

function HashLink({ hash, type = 'tx', label, className = '' }) {
  const navigate = useNavigate()
  const path = type === 'block' ? `/explore/block/${label}` : `/explore/tx/${hash}`
  return (
    <Link to={path} className={`hash-link ${className}`}>
      {label || truncateHash(hash)}
    </Link>
  )
}

function ExplorerHeader({ totalBlocks, totalTx, lastHash, live = false }) {
  return (
    <div className="explore-header">
      <div className="explore-title-row">
        <div className="explore-icon"><i className="fas fa-cube" /></div>
        <div>
          <h1 className="explore-h1">DTEMPEST Chain Explorer</h1>
          <p className="explore-subtitle">Blockchain Explorer &mdash; Real-time block &amp; transaction data</p>
        </div>
        <div className="explore-live" style={{ marginLeft: 12 }}>
          <span className={`live-dot${live ? '' : ' dim'}`}></span>
          <span className="explore-live-text">{live ? 'LIVE' : 'OFFLINE'}</span>
        </div>
      </div>
      <div className="explore-stats">
        <div className="explore-stat">
          <span className="explore-stat-label">Blocks</span>
          <span className="explore-stat-value">{Number(totalBlocks).toLocaleString()}</span>
        </div>
        <div className="explore-stat">
          <span className="explore-stat-label">Transactions</span>
          <span className="explore-stat-value">{Number(totalTx).toLocaleString()}</span>
        </div>
        <div className="explore-stat">
          <span className="explore-stat-label">Latest Hash</span>
          <span className="explore-stat-value mono-xs">{truncateHash(lastHash, 8, 6)}</span>
        </div>
      </div>
    </div>
  )
}

function SearchBar() {
  const [q, setQ] = useState('')
  const navigate = useNavigate()

  const handleSearch = async (e) => {
    e.preventDefault()
    const query = q.trim()
    if (!query) return
    if (/^\d+$/.test(query)) {
      navigate(`/explore/block/${query}`)
      return
    }
    if (query.length === 64 || (query.startsWith('0x') && query.length === 66)) {
      const clean = query.replace(/^0x/, '')
      try {
        const res = await fetch('/api/explore/search', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ query: clean }),
        })
        const data = await res.json()
        if (data.type === 'tx') { navigate(`/explore/tx/${data.hash}`); return }
        if (data.type === 'block') { navigate(`/explore/block/${data.block_number}`); return }
      } catch {}
    }
    navigate(`/explore/tx/${query.replace(/^0x/, '')}`)
  }

  return (
    <form className="explore-search" onSubmit={handleSearch}>
      <i className="fas fa-search explore-search-icon" />
      <input
        className="explore-search-input"
        type="text"
        placeholder="Search by TX hash / Block number / Block hash..."
        value={q}
        onChange={e => setQ(e.target.value)}
      />
      <button className="explore-search-btn" type="submit">Search</button>
    </form>
  )
}

function BlockRow({ block }) {
  if (!block) return null
  const r = block.reward || {}
  const bn = Number(block.block_number)
  return (
    <tr className="explore-row">
      <td className="explore-cell"><Link to={`/explore/block/${bn}`} className="hash-link">{bn.toLocaleString()}</Link></td>
      <td className="explore-cell mono-xs"><Link to={`/explore/block/${bn}`} className="hash-link">{truncateHash(block.hash)}</Link> <CopyButton text={block.hash} /></td>
      <td className="explore-cell">{Number(r.amount || 0).toFixed(Number(r.precision || 6) > 2 ? 4 : 2)} {String(r.symbol || '')}</td>
      <td className="explore-cell">{Number(block.tx_count || 0)}</td>
      <td className="explore-cell">{timeAgo(block.timestamp)}</td>
      <td className="explore-cell mono-xs">{String(block.miner || '').slice(-8)}</td>
    </tr>
  )
}

function TxRow({ tx }) {
  if (!tx) return null
  const bn = tx.block_number != null ? Number(tx.block_number) : null
  const fromLabel = String(tx.from || '').length > 12 ? String(tx.from).slice(0, 8) + '...' : String(tx.from || '')
  const confs = Number(tx.confirmations || 0)
  const finalN = Number(tx.final_confirmations || 10)
  const isFinal = confs >= finalN
  return (
    <tr className="explore-row">
      <td className="explore-cell mono-xs"><Link to={`/explore/tx/${tx.tx_hash}`} className="hash-link">{truncateHash(tx.tx_hash)}</Link> <CopyButton text={tx.tx_hash} /></td>
      <td className="explore-cell">{bn != null ? <Link to={`/explore/block/${bn}`} className="hash-link">{bn.toLocaleString()}</Link> : <span className="text-dim">—</span>}</td>
      <td className="explore-cell"><TxTypeBadge type={tx.type} /></td>
      <td className="explore-cell">{Number(tx.amount || 0).toFixed(Number(tx.precision || 6) > 2 ? 4 : 2)} {String(tx.token || '')}</td>
      <td className="explore-cell mono-xs" title={tx.from}>{fromLabel}</td>
      <td className="explore-cell">{timeAgo(tx.timestamp)}</td>
      <td className="explore-cell">
        <span className={`conf-badge ${isFinal ? 'final' : confs > 0 ? 'live' : 'pending'}`} title={`${confs} confirmations`}>
          {confs > 0 ? (isFinal ? `✓ ${confs}` : `${confs}/${finalN}`) : '—'}
        </span>
      </td>
    </tr>
  )
}

function BlockTable({ blocks }) {
  if (!blocks?.length) return <div className="explore-empty">No blocks found</div>
  return (
    <div className="explore-table-wrap">
      <table className="explore-table">
        <thead>
          <tr>
            <th>Block</th>
            <th>Hash</th>
            <th>Reward</th>
            <th>Txs</th>
            <th>Age</th>
            <th>Miner</th>
          </tr>
        </thead>
        <tbody>{blocks.map(b => <BlockRow key={b.block_number} block={b} />)}</tbody>
      </table>
    </div>
  )
}

function TxTable({ txs }) {
  if (!txs?.length) return <div className="explore-empty">No transactions found</div>
  return (
    <div className="explore-table-wrap">
      <table className="explore-table">
        <thead>
          <tr>
      <th>Tx Hash</th>
      <th>Block</th>
      <th>Type</th>
      <th>Amount</th>
      <th>From</th>
      <th>Age</th>
      <th>Confirmations</th>
          </tr>
        </thead>
        <tbody>{txs.map(t => <TxRow key={t.tx_hash} tx={t} />)}</tbody>
      </table>
    </div>
  )
}

function Pagination({ page, totalPages, onPageChange }) {
  if (totalPages <= 1) return null
  return (
    <div className="explore-pagination">
      <button disabled={page <= 1} onClick={() => onPageChange(page - 1)}>
        <i className="fas fa-chevron-left" /> Prev
      </button>
      <span className="explore-page-info">Page {page} of {totalPages}</span>
      <button disabled={page >= totalPages} onClick={() => onPageChange(page + 1)}>
        Next <i className="fas fa-chevron-right" />
      </button>
    </div>
  )
}

function DetailRow({ label, value, mono = false, copy = false, children }) {
  return (
    <div className="detail-row">
      <span className="detail-label">{label}</span>
      <span className={`detail-value${mono ? ' mono' : ''}`}>
        {children || String(value || '—')}
        {copy && value && <CopyButton text={value} />}
      </span>
    </div>
  )
}

function BlockDetail() {
  const { blockNumber } = useParams()
  const navigate = useNavigate()
  const { data, loading, error } = useApi(`/api/explore/block/${blockNumber}`)

  if (loading) return <div className="explore-loading"><i className="fas fa-cube fa-spin" /> Loading block #{blockNumber}…</div>
  if (error || !data?.block) return <div className="explore-error">Block #{blockNumber} not found</div>

  const b = data.block
  const nav = data.nav || {}
  const r = b.reward || {}

  return (
    <div className="explore-detail">
      <div className="detail-header">
        <button className="detail-back" onClick={() => navigate('/explore')}>
          <i className="fas fa-arrow-left" /> Back to Explorer
        </button>
        <h2><i className="fas fa-cube" /> Block #{Number(b.block_number).toLocaleString()}</h2>
      </div>

      <div className="detail-card">
        <h3 className="detail-section-title"><i className="fas fa-info-circle" /> Overview</h3>
        <DetailRow label="Block Hash" value={b.hash} mono copy />
              <DetailRow label="Previous Hash" value={b.prev_hash} mono copy>
                {b.prev_hash && b.prev_hash !== ZERO_HASH
                  ? <Link to={nav.prev_block_number != null ? `/explore/block/${nav.prev_block_number}` : '#'} className="hash-link">{truncateHash(b.prev_hash)}</Link>
                  : <span className="text-dim">Genesis</span>}
                {b.prev_hash && <CopyButton text={b.prev_hash} />}
              </DetailRow>
        <DetailRow label="Timestamp" value={formatTimestamp(b.timestamp)} />
        <DetailRow label="Transactions" value={`${Number(b.tx_count || 0)} txs`} />
        <DetailRow label="Merkle Root" value={b.merkle_root} mono copy />
        <DetailRow label="Nonce" value={b.nonce} mono />
        <DetailRow label="Chain ID" value={b.chain_id} mono copy />
        <DetailRow label="Chain Version" value={`v${b.chain_version || 1}`} />
        <DetailRow label="Confirmations" value="">
          <ConfirmationProgress confs={Number(data.confirmations || 0)} finalN={Number(data.final_confirmations || 10)} height={Number(data.network_height || 0)} />
        </DetailRow>
      </div>

      <div className="detail-card">
        <h3 className="detail-section-title"><i className="fas fa-hard-hat" /> Miner</h3>
        <DetailRow label="Miner ID" value={b.miner} mono copy />
        <DetailRow label="Miner Level" value={String(b.miner_level || data.miner_level || '?')} />
        <DetailRow label="Miner Rank" value={String(b.miner_rank || '?')} />
        <DetailRow label="Streak" value={`${String(b.streak || 0)} days`} />
      </div>

      <div className="detail-card">
        <h3 className="detail-section-title"><i className="fas fa-coins" /> Reward</h3>
        <DetailRow label="Token" value={String(r.symbol || '')} />
        <DetailRow label="Amount" value={Number(r.amount || 0).toFixed(Number(r.precision || 6) > 2 ? 4 : 2)} mono />
        <DetailRow label="XP Gained" value={`+${String(b.xp_gain || 0)}`} />
      </div>

      {b.upgrades_snapshot && Object.keys(b.upgrades_snapshot).length > 0 && (
        <div className="detail-card">
          <h3 className="detail-section-title"><i className="fas fa-bolt" /> Active Upgrades</h3>
          {Object.entries(b.upgrades_snapshot).map(([k, v]) => (
            <DetailRow key={k} label={k} value={`Lv${v}`} />
          ))}
        </div>
      )}

      {data.transactions?.length > 0 && (
        <div className="detail-card">
          <h3 className="detail-section-title"><i className="fas fa-exchange-alt" /> Transactions</h3>
          <TxTable txs={data.transactions} />
        </div>
      )}

      <div className="detail-nav">
        {nav.prev_block_number != null && (
          <button className="btn-secondary" onClick={() => navigate(`/explore/block/${nav.prev_block_number}`)}>
            <i className="fas fa-chevron-left" /> Block {nav.prev_block_number}
          </button>
        )}
        {nav.next_block_number != null && (
          <button className="btn-primary" onClick={() => navigate(`/explore/block/${nav.next_block_number}`)}>
            Block {nav.next_block_number} <i className="fas fa-chevron-right" />
          </button>
        )}
      </div>
    </div>
  )
}

function ConfirmationProgress({ confs, finalN, height }) {
  const pct = Math.min(100, Math.round((confs / Math.max(1, finalN)) * 100))
  const isFinal = confs >= finalN
  return (
    <div style={{ width: '100%', minWidth: 240 }}>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 6, fontFamily: 'var(--font-mono)', fontSize: 11 }}>
        <span style={{ color: isFinal ? 'var(--emerald)' : confs > 0 ? 'var(--cyan)' : 'var(--text-dim)', fontWeight: 700 }}>
          {isFinal ? <><i className="fas fa-check-circle" /> FINAL</> : confs > 0 ? <><i className="fas fa-sync fa-spin" /> CONFIRMING</> : <><i className="fas fa-clock" /> PENDING</>}
        </span>
        <span style={{ color: 'var(--text-secondary)' }}>{confs} / {finalN} confs</span>
      </div>
      <div style={{ height: 10, background: 'var(--bg-dark)', borderRadius: 6, overflow: 'hidden', border: '1px solid var(--border-dim)' }}>
        <div style={{ height: '100%', width: `${pct}%`, background: isFinal ? 'var(--emerald)' : 'var(--cyan)', borderRadius: 6, transition: 'width 0.6s ease' }} />
      </div>
      {height > 0 && <div style={{ marginTop: 6, fontFamily: 'var(--font-mono)', fontSize: 9, color: 'var(--text-dim)', letterSpacing: 1 }}>NETWORK HEIGHT: {Number(height).toLocaleString()}</div>}
    </div>
  )
}

function TxDetail() {
  const { txHash } = useParams()
  const navigate = useNavigate()
  const { data, loading, error } = useApi(`/api/explore/tx/${txHash}`)
  const { blocks: liveBlocks } = useRealtimeEvents({ limit: 5 })

  if (loading) return <div className="explore-loading"><i className="fas fa-cog fa-spin" /> Loading transaction…</div>
  if (error || !data?.tx) return <div className="explore-error">Transaction not found</div>

  const tx = data.tx
  const block = data.block

  const liveHeight = Math.max(
    Number(data.network_height || 0),
    ...(liveBlocks || []).map(b => Number(b.block_number) || 0)
  )
  const blockNum = tx.block_number != null ? Number(tx.block_number) : null
  const confs = blockNum != null ? Math.max(1, liveHeight - blockNum + 1) : 0
  const finalN = Number(tx.final_confirmations || 10)

  return (
    <div className="explore-detail">
      <div className="detail-header">
        <button className="detail-back" onClick={() => navigate('/explore')}>
          <i className="fas fa-arrow-left" /> Back to Explorer
        </button>
        <h2><i className="fas fa-exchange-alt" /> Transaction Details</h2>
      </div>

      <div className="detail-card">
        <h3 className="detail-section-title"><i className="fas fa-info-circle" /> Overview</h3>
        <DetailRow label="TX Hash" value={tx.tx_hash} mono copy />
        <DetailRow label="Block" value="">
          {tx.block_number != null && block && <Link to={`/explore/block/${tx.block_number}`} className="hash-link">#{Number(tx.block_number).toLocaleString()}</Link>}
          {tx.block_number == null && <span className="text-dim">Event TX (no block)</span>}
        </DetailRow>
        {tx.block_hash && (
          <DetailRow label="Block Hash" value={tx.block_hash} mono copy>
            <Link to={`/explore/block/${tx.block_number}`} className="hash-link">{truncateHash(tx.block_hash)}</Link>
            <CopyButton text={tx.block_hash} />
          </DetailRow>
        )}
        <DetailRow label="Timestamp" value={formatTimestamp(tx.timestamp)} />
        <DetailRow label="Status" value="">
          <span className={`tx-status ${tx.confirmations_status === 'final' ? 'confirmed' : tx.confirmations_status === 'pending' ? 'pending' : 'live'}`}>
            <i className={`fas ${tx.confirmations_status === 'final' ? 'fa-check-circle' : tx.confirmations_status === 'pending' ? 'fa-clock' : 'fa-sync'}`} />
            {tx.confirmations_status === 'final' ? ' Final' : tx.confirmations_status === 'pending' ? ' Pending' : ' Confirming'}
          </span>
        </DetailRow>
        <DetailRow label="Confirmations" value="">
          <ConfirmationProgress confs={confs} finalN={finalN} height={liveHeight} />
        </DetailRow>
        <DetailRow label="Nonce" value={String(tx.nonce || 0)} mono />
        <DetailRow label="Chain ID" value={tx.chain_id} mono copy />
      </div>

      <div className="detail-card">
        <h3 className="detail-section-title"><i className="fas fa-exchange-alt" /> Transfer</h3>
        <DetailRow label="From" value={tx.from} mono copy />
        <DetailRow label="To" value={tx.to || tx.user_id} mono copy />
        <DetailRow label="Type" value="">
          <TxTypeBadge type={tx.type} />
        </DetailRow>
        <DetailRow label="Token" value={String(tx.token || '')} />
        <DetailRow label="Amount" value={Number(tx.amount || 0).toFixed(Number(tx.precision || 6) > 2 ? 4 : 2)} mono />
        <DetailRow label="Description" value={String(tx.description || '')} />
        {tx.extra && Object.keys(tx.extra).length > 0 && (
          <>
            {Object.entries(tx.extra).map(([k, v]) => (
              <DetailRow key={k} label={k.replace(/_/g, ' ').replace(/\b\w/g, c => c.toUpperCase())} value={String(v)} />
            ))}
          </>
        )}
      </div>

      {block && (
        <div className="detail-card">
          <h3 className="detail-section-title"><i className="fas fa-cube" /> Block Info</h3>
          <DetailRow label="Block Number" value="">
            <Link to={`/explore/block/${block.block_number}`} className="hash-link">{Number(block.block_number).toLocaleString()}</Link>
          </DetailRow>
          <DetailRow label="Miner" value={block.miner} mono copy />
          <DetailRow label="Merkle Root" value={block.merkle_root} mono copy />
          <DetailRow label="Streak" value={`${String(block.streak || 0)} days`} />
          <DetailRow label="XP Gained" value={`+${String(block.xp_gain || 0)}`} />
        </div>
      )}
    </div>
  )
}

function ExploreHome() {
  const location = useLocation()
  const params = new URLSearchParams(location.search)
  const [page, setPage] = useState(Number(params.get('page') || 1))
  const [tab, setTab] = useState('blocks')
  const [txType, setTxType] = useState('')
  const { data, loading } = useApi(`/api/explore?page=${page}`)
  const { data: txData, loading: txLoading } = useApi(`/api/explore/txs?page=${page}${txType ? '&type=' + txType : ''}`)
  const { connected, blocks: liveBlocks, txs: liveTxs } = useRealtimeEvents({ limit: 25 })

  useEffect(() => { setPage(1) }, [tab, txType])

  if (loading && !data) return <div className="explore-loading"><i className="fas fa-cube fa-spin" /> Loading explorer...</div>

  const d = data || {}
  const td = txData || {}
  const typeCounts = td.type_counts || {}

  const mergedBlocks = page === 1
    ? (liveBlocks || []).concat(d.blocks || [])
        .filter((b, i, arr) => arr.findIndex(x => String(x.block_number) === String(b.block_number)) === i)
        .slice(0, 25)
    : (d.blocks || [])

  const mergedTxs = txType
    ? (td.transactions || [])
    : (page === 1
        ? (liveTxs || []).concat(td.transactions || [])
            .filter((t, i, arr) => arr.findIndex(x => x.tx_hash === t.tx_hash) === i)
            .slice(0, 25)
        : (td.transactions || []))

  return (
    <div className="explore-home">
      <ExplorerHeader
        totalBlocks={d.total_blocks || 0}
        totalTx={d.total_transactions || 0}
        lastHash={d.last_block_hash || ''}
        live={connected}
      />
      <SearchBar />
      <div className="explore-tabs">
        <button className={`explore-tab${tab === 'blocks' ? ' active' : ''}`} onClick={() => setTab('blocks')}>
          <i className="fas fa-cube" /> Blocks
        </button>
        <button className={`explore-tab${tab === 'txs' ? ' active' : ''}`} onClick={() => setTab('txs')}>
          <i className="fas fa-exchange-alt" /> Transactions
        </button>
        {connected && (
          <span className="explore-live-badge">
            <span className="live-dot"></span> LIVE FEED
          </span>
        )}
      </div>
      {tab === 'blocks' ? (
        <>
          <BlockTable blocks={mergedBlocks} />
          <Pagination page={page} totalPages={d.total_pages || 1} onPageChange={setPage} />
        </>
      ) : (
        <>
          <div className="explore-type-filters">
            <button className={`type-filter-btn${!txType ? ' active' : ''}`} onClick={() => setTxType('')}>All ({Object.values(typeCounts).reduce((a, b) => a + b, 0)})</button>
            {Object.entries(TX_TYPE_CONFIG).map(([key, cfg]) => (
              <button key={key} className={`type-filter-btn${txType === key ? ' active' : ''}`} onClick={() => setTxType(key)}>
                <i className={`fas ${cfg.icon}`} /> {cfg.label} ({typeCounts[key] || 0})
              </button>
            ))}
          </div>
          <TxTable txs={mergedTxs} />
          <Pagination page={page} totalPages={td.total_pages || 1} onPageChange={setPage} />
        </>
      )}
    </div>
  )
}

export default function Explore() {
  const location = useLocation()
  const path = location.pathname

  if (path.startsWith('/explore/block/')) return <BlockDetail />
  if (path.startsWith('/explore/tx/')) return <TxDetail />
  return <ExploreHome />
}
