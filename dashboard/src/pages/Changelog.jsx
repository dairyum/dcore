import { useEffect, useState } from 'react'

// Raw hex, matching the CSS custom properties in theme-v4.css — needed as
// literal hex (not var(--x)) because these get a hex alpha suffix appended
// below, which only works on an actual hex string, not on a var() call.
const TAG_COLORS = {
  Feature: '#7fe0b4',   // --emerald
  Update: '#ffa565',    // --accent / --cyan
  Bugfix: '#f0787f',    // --red
  Security: '#e6c17a',  // --gold
  Removed: '#d98fd6',   // --magenta
}

function TagBadge({ tag }) {
  if (!tag) return null
  const color = TAG_COLORS[tag] || '#6b6b78'
  return (
    <span style={{
      fontSize: 11, fontWeight: 700, letterSpacing: 0.5, textTransform: 'uppercase',
      color, border: `1px solid ${color}55`, background: `${color}15`,
      borderRadius: 999, padding: '3px 10px',
    }}>
      {tag}
    </span>
  )
}

export default function Changelog() {
  const [entries, setEntries] = useState([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState(null)

  useEffect(() => {
    fetch('/api/changelog')
      .then(r => r.ok ? r.json() : Promise.reject(new Error('Failed to load changelog')))
      .then(d => setEntries(d.entries || []))
      .catch(e => setError(e.message))
      .finally(() => setLoading(false))
  }, [])

  return (
    <>
      <div className="page-hero">
        <h1 className="page-title">Changelog</h1>
        <p className="page-subtitle">Everything shipped to DTEMPEST, straight from the same log the bot's own `/changelog` command reads.</p>
      </div>

      <div className="panel">
        {loading ? (
          <div style={{ color: 'var(--text-secondary)', fontSize: 14, padding: '20px 0', textAlign: 'center' }}>
            <i className="fas fa-circle-notch fa-spin"></i> Loading changelog...
          </div>
        ) : error ? (
          <div style={{ color: 'var(--red)', fontSize: 14, padding: '20px 0', textAlign: 'center' }}>
            <i className="fas fa-triangle-exclamation"></i> {error}
          </div>
        ) : entries.length === 0 ? (
          <div style={{ color: 'var(--text-secondary)', fontSize: 14, padding: '20px 0', textAlign: 'center' }}>
            No changelog entries yet.
          </div>
        ) : (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
            {entries.map(e => (
              <div
                key={e.entry_id}
                style={{
                  background: 'var(--bg-input)', border: '1px solid var(--border-dim)',
                  borderRadius: 10, padding: '16px 18px',
                }}
              >
                <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: 8, marginBottom: 8 }}>
                  <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
                    <span style={{ fontFamily: 'var(--font-mono)', fontSize: 12, color: 'var(--text-dim)' }}>#{e.entry_id}</span>
                    <span style={{ fontWeight: 700, fontSize: 15 }}>{e.title}</span>
                    <TagBadge tag={e.tag} />
                  </div>
                  <span style={{ fontSize: 12, color: 'var(--text-dim)', fontFamily: 'var(--font-mono)' }}>
                    {e.date}{e.author_name ? ` · ${e.author_name}` : ''}
                  </span>
                </div>
                <div style={{ fontSize: 14, color: 'var(--text-secondary)', lineHeight: 1.6, whiteSpace: 'pre-wrap' }}>
                  {e.description}
                </div>
              </div>
            ))}
          </div>
        )}
      </div>
    </>
  )
}
