import { useEffect, useMemo, useState } from 'react'

function groupByTarget(reports) {
  const map = new Map()
  for (const r of reports) {
    if (!map.has(r.target_id)) {
      map.set(r.target_id, {
        target_id: r.target_id,
        target_name: r.target_name,
        target_avatar: r.target_avatar,
        entries: [],
      })
    }
    map.get(r.target_id).entries.push(r)
  }
  // Newest activity first
  return [...map.values()].sort((a, b) => {
    const aLatest = a.entries[0]?.reviewed_at || ''
    const bLatest = b.entries[0]?.reviewed_at || ''
    return bLatest.localeCompare(aLatest)
  })
}

export default function Scammers() {
  const [reports, setReports] = useState([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState(null)
  const [query, setQuery] = useState('')

  useEffect(() => {
    fetch('/api/scam-reports')
      .then(r => r.ok ? r.json() : Promise.reject(new Error('Failed to load reports')))
      .then(d => setReports(d.reports || []))
      .catch(e => setError(e.message))
      .finally(() => setLoading(false))
  }, [])

  const grouped = useMemo(() => groupByTarget(reports), [reports])
  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase()
    if (!q) return grouped
    return grouped.filter(g => g.target_name?.toLowerCase().includes(q) || g.target_id.includes(q))
  }, [grouped, query])

  const inputStyle = {
    width: '100%', padding: '10px 12px', borderRadius: 8,
    background: 'var(--bg-input)', border: '1px solid var(--border-dim)',
    color: 'var(--text-primary)', fontFamily: 'var(--font-body)', fontSize: 14,
  }

  return (
    <>
      <div className="page-hero">
        <h1 className="page-title">SCAM ALERTS</h1>
        <p className="page-subtitle">
          Community-reported scammers, reviewed by an admin before appearing here. Spotted one?
          Report them in Discord with <code>/report_scam</code>.
        </p>
      </div>

      <div className="panel" style={{ marginBottom: 20 }}>
        <input
          type="text"
          placeholder="Search by name or user ID..."
          value={query}
          onChange={e => setQuery(e.target.value)}
          style={inputStyle}
        />
      </div>

      <div className="panel">
        {loading ? (
          <div style={{ color: 'var(--text-secondary)', fontSize: 14, padding: '20px 0', textAlign: 'center' }}>
            <i className="fas fa-circle-notch fa-spin"></i> Loading...
          </div>
        ) : error ? (
          <div style={{ color: 'var(--red)', fontSize: 14, padding: '20px 0', textAlign: 'center' }}>
            <i className="fas fa-triangle-exclamation"></i> {error}
          </div>
        ) : filtered.length === 0 ? (
          <div style={{ color: 'var(--text-secondary)', fontSize: 14, padding: '20px 0', textAlign: 'center' }}>
            {reports.length === 0 ? 'No confirmed reports yet — that\'s a good thing.' : 'No matches for that search.'}
          </div>
        ) : (
          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(300px, 1fr))', gap: 14 }}>
            {filtered.map(g => (
              <div
                key={g.target_id}
                style={{
                  background: 'var(--bg-input)', border: '1px solid #f0787f55',
                  borderRadius: 10, padding: 16,
                }}
              >
                <div style={{ display: 'flex', alignItems: 'center', gap: 10, marginBottom: 10 }}>
                  {g.target_avatar
                    ? <img src={g.target_avatar} alt="" style={{ width: 40, height: 40, borderRadius: '50%' }} />
                    : <div style={{ width: 40, height: 40, borderRadius: '50%', background: 'var(--bg-panel)', display: 'flex', alignItems: 'center', justifyContent: 'center' }}><i className="fas fa-user" style={{ color: 'var(--text-dim)' }}></i></div>
                  }
                  <div>
                    <div style={{ fontWeight: 700, fontSize: 14 }}>{g.target_name}</div>
                    <div style={{ fontFamily: 'var(--font-mono)', fontSize: 11, color: 'var(--text-dim)' }}>{g.target_id}</div>
                  </div>
                  <span style={{
                    marginLeft: 'auto', fontSize: 11, fontWeight: 700, textTransform: 'uppercase',
                    color: 'var(--red)', border: '1px solid #f0787f55', background: '#f0787f15',
                    borderRadius: 999, padding: '3px 8px', whiteSpace: 'nowrap',
                  }}>
                    {g.entries.length} report{g.entries.length !== 1 ? 's' : ''}
                  </span>
                </div>
                <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
                  {g.entries.slice(0, 3).map(e => (
                    <div key={e.report_id} style={{ fontSize: 13, color: 'var(--text-secondary)', lineHeight: 1.5, borderLeft: '2px solid var(--border-dim)', paddingLeft: 10 }}>
                      {e.reason}
                      <div style={{ fontSize: 11, color: 'var(--text-dim)', marginTop: 2, fontFamily: 'var(--font-mono)' }}>
                        {(e.reviewed_at || e.created_at || '').slice(0, 10)}
                      </div>
                    </div>
                  ))}
                  {g.entries.length > 3 && (
                    <div style={{ fontSize: 12, color: 'var(--text-dim)' }}>...and {g.entries.length - 3} more report{g.entries.length - 3 !== 1 ? 's' : ''}</div>
                  )}
                </div>
              </div>
            ))}
          </div>
        )}
      </div>

      <div style={{ marginTop: 20, fontSize: 12, color: 'var(--text-dim)', textAlign: 'center' }}>
        These are community reports reviewed by DTEMPEST admins for plausibility, not a legal determination —
        always verify independently before trading with anyone.
      </div>
    </>
  )
}
