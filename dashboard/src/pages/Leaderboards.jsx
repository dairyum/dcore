import { useState } from 'react'
import { useApiLeaderboards } from '../hooks/useApi'

const TABS = [
  { key: 'miners', label: 'Miners', icon: 'fas fa-hammer' },
  { key: 'level', label: 'Level', icon: 'fas fa-star' },
  { key: 'streaks', label: 'Streaks', icon: 'fas fa-fire' },
  { key: 'tippers', label: 'Tippers', icon: 'fas fa-hand-holding-dollar' },
  { key: 'wealth', label: 'Wealth', icon: 'fas fa-sack-dollar' },
  { key: 'reputation', label: 'Reputation', icon: 'fas fa-handshake' },
]

const REPUTATION_TIER_COLORS = {
  Legend: 'var(--magenta)',
  Reputable: 'var(--gold)',
  Trusted: 'var(--emerald)',
  New: 'var(--cyan)',
  Unranked: 'var(--text-dim)',
}

function rankBadge(i) {
  if (i === 0) return <span className="rank-badge rank-1">1</span>
  if (i === 1) return <span className="rank-badge rank-2">2</span>
  if (i === 2) return <span className="rank-badge rank-3">3</span>
  return <span className="rank-badge rank-n">{i + 1}</span>
}

function UserCell({ e }) {
  return (
    <td>
      <div className="ub-cell">
        {e?.avatar ? (
          <img className="ub-avatar" src={e.avatar} alt="" loading="lazy" />
        ) : (
          <span className="ub-avatar ub-placeholder"><i className="fas fa-user"></i></span>
        )}
        <span className="ub-name">{e?.name ?? e?.user_id ?? ''}</span>
      </div>
    </td>
  )
}

export default function Leaderboards() {
  const [tab, setTab] = useState('miners')
  const [page, setPage] = useState(1)

  const handleTab = (key) => { setTab(key); setPage(1) }

  const { data, loading } = useApiLeaderboards(tab, page)
  const entries = data?.entries || []
  const totalPages = data?.total_pages || 1
  const perPage = data?.per_page || 25
  const offset = (page - 1) * perPage

  if (loading && !data) return <div className="panel" style={{ textAlign: 'center', padding: 60, color: 'var(--text-dim)' }}>Loading leaderboards...</div>

  return (
    <>
      <div className="section-header" style={{ marginTop: 12 }}>
        <div className="section-icon"><i className="fas fa-trophy"></i></div>
        <div className="section-title">LEADERBOARDS</div>
        <div className="section-desc">GLOBAL RANKINGS</div>
      </div>

      <div className="lb-tabs">
        {TABS.map(t => (
          <button key={t.key} className={`lb-tab${tab === t.key ? ' active' : ''}`} onClick={() => handleTab(t.key)}>
            <i className={t.icon}></i> {t.label}
          </button>
        ))}
      </div>

  <div className="panel lb-panel">
{tab === 'miners' && (
  <>
    <div className="panel-title"><i className="fas fa-hammer"></i> TOP MINERS BY BLOCKS</div>
    <table className="ranking-table">
      <thead><tr><th>#</th><th>Miner</th><th>Blocks</th><th>Streak</th><th>Rank</th></tr></thead>
      <tbody>{entries.map((e, i) => (
        <tr key={i}><td>{rankBadge(offset + i)}</td><UserCell e={e} /><td style={{ fontFamily: 'var(--font-display)', fontWeight: 700, color: 'var(--gold)' }}>{Number(e.total_blocks || 0).toLocaleString()}</td><td style={{ color: 'var(--orange)' }}>{Number(e.streak || 0)}d</td><td><span className="rank-tag">{String(e.rank_name ?? '')}</span></td></tr>
      ))}</tbody>
    </table>
  </>
)}
{tab === 'level' && (
  <>
    <div className="panel-title"><i className="fas fa-star"></i> TOP USERS BY LEVEL</div>
    <table className="ranking-table">
      <thead><tr><th>#</th><th>User</th><th>Level</th><th>XP</th><th>Rank</th></tr></thead>
      <tbody>{entries.map((e, i) => (
        <tr key={i}><td>{rankBadge(offset + i)}</td><UserCell e={e} /><td style={{ fontFamily: 'var(--font-display)', fontWeight: 700, color: 'var(--magenta)' }}>{Number(e.level || 0)}</td><td style={{ fontFamily: 'var(--font-mono)', color: 'var(--cyan)' }}>{Number(e.xp || 0).toLocaleString()}</td><td><span className="rank-tag">{String(e.rank_name ?? '')}</span></td></tr>
      ))}</tbody>
    </table>
  </>
)}
{tab === 'streaks' && (
  <>
    <div className="panel-title"><i className="fas fa-fire"></i> TOP MINING STREAKS</div>
    <table className="ranking-table">
      <thead><tr><th>#</th><th>Miner</th><th>Streak</th><th>Blocks</th></tr></thead>
      <tbody>{entries.map((e, i) => (
        <tr key={i}><td>{rankBadge(offset + i)}</td><UserCell e={e} /><td style={{ fontFamily: 'var(--font-display)', fontWeight: 700, color: 'var(--orange)' }}>{Number(e.streak || 0)}d</td><td style={{ color: 'var(--gold)' }}>{Number(e.total_blocks || 0).toLocaleString()}</td></tr>
      ))}</tbody>
    </table>
  </>
)}
{tab === 'tippers' && (
  <>
    <div className="panel-title"><i className="fas fa-hand-holding-dollar"></i> TOP TIPPERS BY VOLUME</div>
    <table className="ranking-table">
      <thead><tr><th>#</th><th>User</th><th>Total Tipped</th><th>Tips Count</th></tr></thead>
      <tbody>{entries.map((e, i) => (
        <tr key={i}><td>{rankBadge(offset + i)}</td><UserCell e={e} /><td style={{ fontFamily: 'var(--font-display)', fontWeight: 700, color: 'var(--magenta)' }}>{Number(e.total_tipped || 0).toFixed(2)}</td><td style={{ color: 'var(--cyan)' }}>{Number(e.tip_count || 0)}</td></tr>
      ))}</tbody>
    </table>
  </>
)}
{tab === 'reputation' && (
  <>
    <div className="panel-title"><i className="fas fa-handshake"></i> TOP REPUTATION BY VOUCHES</div>
    <table className="ranking-table">
      <thead><tr><th>#</th><th>User</th><th>Vouches</th><th>Tier</th></tr></thead>
      <tbody>{entries.map((e, i) => (
        <tr key={i}>
          <td>{rankBadge(offset + i)}</td>
          <UserCell e={e} />
          <td style={{ fontFamily: 'var(--font-display)', fontWeight: 700, color: 'var(--emerald)' }}>{Number(e.vouch_count || 0)}</td>
          <td><span className="rank-tag" style={{ color: REPUTATION_TIER_COLORS[e.tier] || 'var(--text-dim)' }}>{String(e.tier ?? '')}</span></td>
        </tr>
      ))}</tbody>
    </table>
  </>
)}
{tab === 'wealth' && (
  <>
    <div className="panel-title"><i className="fas fa-sack-dollar"></i> TOP WALLETS BY USD VALUE</div>
    <table className="ranking-table">
      <thead><tr><th>#</th><th>User</th><th>Level</th><th>USD Value</th></tr></thead>
      <tbody>{entries.map((e, i) => (
        <tr key={i}><td>{rankBadge(offset + i)}</td><UserCell e={e} /><td style={{ fontFamily: 'var(--font-display)', fontWeight: 700, color: 'var(--magenta)' }}>{Number(e.level || 0)}</td><td style={{ fontFamily: 'var(--font-display)', fontWeight: 700, color: 'var(--emerald)' }}>${Number(e.total_usd || 0).toFixed(2)}</td></tr>
      ))}</tbody>
    </table>
  </>
)}
</div>

      {totalPages > 1 && (
        <div className="pagination">
          <button className="page-btn" disabled={page <= 1} onClick={() => setPage(p => p - 1)}><i className="fas fa-chevron-left"></i> Prev</button>
          <span className="page-info">Page {page} / {totalPages}</span>
          <button className="page-btn" disabled={page >= totalPages} onClick={() => setPage(p => p + 1)}>Next <i className="fas fa-chevron-right"></i></button>
        </div>
      )}
    </>
  )
}
