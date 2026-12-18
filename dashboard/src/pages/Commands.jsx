import { useLocation } from 'react-router-dom'
import { useState, useEffect } from 'react'
import { useApiCommands } from '../hooks/useApi'

const fmtCount = (n) => {
  n = Number(n) || 0
  if (n >= 1000000) return (n / 1000000).toFixed(1) + 'M'
  if (n >= 1000) return (n / 1000).toFixed(1) + 'k'
  return String(n)
}

function CopyBtn({ text }) {
  const [copied, setCopied] = useState(false)

  const fallbackCopy = (value) => {
    const ta = document.createElement('textarea')
    ta.value = String(value)
    ta.setAttribute('readonly', '')
    ta.style.position = 'fixed'
    ta.style.top = '-1000px'
    ta.style.left = '-1000px'
    document.body.appendChild(ta)
    ta.select()
    ta.setSelectionRange(0, ta.value.length)
    let ok = false
    try {
      ok = document.execCommand('copy')
    } catch (e) {
      ok = false
    }
    document.body.removeChild(ta)
    return ok
  }

  const copy = async () => {
    const value = String(text || '')
    let ok = false
    try {
      if (navigator.clipboard && window.isSecureContext) {
        await navigator.clipboard.writeText(value)
        ok = true
      }
    } catch (e) {
      ok = false
    }
    if (!ok) ok = fallbackCopy(value)
    setCopied(true)
    setTimeout(() => setCopied(false), 1500)
  }

  return (
    <button type="button" className="cmd-copy" onClick={copy} title="Copy command" aria-label="Copy command">
      <i className={`fas ${copied ? 'fa-check' : 'fa-copy'}`} style={{ color: copied ? 'var(--emerald)' : 'var(--text-dim)' }} />
    </button>
  )
}

function UsageBadge({ count }) {
  const n = Number(count) || 0
  return (
    <span className="usage-badge" title={`${n.toLocaleString()} times used`}>
      <i className="fas fa-fire"></i> {fmtCount(n)}
    </span>
  )
}

export default function Commands() {
  const location = useLocation()
  const [search, setSearch] = useState('')
  useEffect(() => { setSearch(new URLSearchParams(location.search).get('q') || '') }, [location.key, location.search])
  const [collapsed, setCollapsed] = useState({})
  const { data, loading } = useApiCommands()

  if (loading) return <div className="panel" style={{ textAlign: 'center', padding: 60, color: 'var(--text-dim)' }}>Loading commands...</div>

  const sections = data?.sections || {}
  const topCommands = data?.top_commands || []
  const totalUsage = data?.total_usage_all || 0

  const totalCommands = Object.values(sections).reduce((s, c) => s + Object.keys(c.commands || {}).length, 0)
  const totalCategories = Object.keys(sections).length
  const q = search.toLowerCase().trim()

  const toggle = (key) => setCollapsed(prev => ({ ...prev, [key]: !prev[key] }))

  const filtered = Object.entries(sections).map(([key, cat]) => {
    const cmds = Object.entries(cat.commands || {}).filter(([name, info]) =>
      !q
      || name.toLowerCase().includes(q)
      || String(info.desc || '').toLowerCase().includes(q)
      || String(info.example || '').toLowerCase().includes(q)
    )
    return { key, cat, cmds }
  }).filter(x => !q || x.cmds.length > 0)

  return (
    <>
      <div className="page-hero">
        <h1 className="page-title">Commands</h1>
        <p className="page-subtitle">
          Interactive command docs. Use slash prefix <code className="page-code">/</code> or custom prefix. Click any command to copy it.
        </p>
      </div>

      <div className="stats-row" style={{ gridTemplateColumns: 'repeat(3,1fr)' }}>
        <div className="stat-card cyan">
          <div className="stat-icon"><i className="fas fa-terminal"></i></div>
          <div className="stat-value">{totalCommands}</div>
          <div className="stat-label">Total Commands</div>
        </div>
        <div className="stat-card magenta">
          <div className="stat-icon"><i className="fas fa-folder"></i></div>
          <div className="stat-value">{totalCategories}</div>
          <div className="stat-label">Categories</div>
        </div>
        <div className="stat-card gold">
          <div className="stat-icon"><i className="fas fa-fire"></i></div>
          <div className="stat-value">{fmtCount(totalUsage)}</div>
          <div className="stat-label">Times Used</div>
        </div>
      </div>

      {topCommands.length > 0 && (
        <section style={{ marginTop: 32 }}>
          <div className="section-header">
            <div className="section-icon" style={{ background: '#e7bd8815', color: 'var(--gold)' }}><i className="fas fa-crown"></i></div>
            <div className="section-title">MOST POPULAR</div>
            <div className="section-desc">LIVE USAGE DATA</div>
          </div>
          <div className="popular-chips">
            {topCommands.slice(0, 12).map((c, i) => (
              <button
                key={c.command}
                className={`popular-chip${q === c.command.toLowerCase() ? ' active' : ''}`}
                onClick={() => setSearch(q === c.command.toLowerCase() ? '' : c.command)}
              >
                <span className="popular-rank">#{i + 1}</span>
                <span className="popular-name">/{c.command}</span>
                <span className="popular-count">{fmtCount(c.total)}</span>
              </button>
            ))}
          </div>
          <p className="popular-hint">Click a command to filter · sourced from live <code style={{ fontFamily: 'var(--font-mono)', fontSize: 11 }}>command_usage</code></p>
        </section>
      )}

      <section style={{ marginTop: 36 }}>
        <div className="section-header">
          <div className="section-icon"><i className="fas fa-terminal"></i></div>
          <div className="section-title">ALL COMMANDS</div>
          <div className="section-desc">SORTED BY POPULARITY</div>
        </div>

        <input className="search-input" type="text" placeholder="Search by name, description or syntax..." value={search} onChange={e => setSearch(e.target.value)} />

        <div className="commands-grid">
          {filtered.map(({ key, cat, cmds }) => {
            const isOpen = !collapsed[key] || (q && cmds.length > 0)
            return (
              <div className="cmd-category" key={key}>
                <div className="cmd-cat-header" onClick={() => !q && toggle(key)}>
                  <span className="cmd-cat-emoji"><i className={`fas ${cat.icon || 'fa-terminal'}`}></i></span>
                  <span className="cmd-cat-name">{cat.name}</span>
                  <span style={{ marginLeft: 'auto', fontFamily: 'var(--font-mono)', fontSize: 11, color: 'var(--text-dim)' }}>
                    {Object.keys(cat.commands || {}).length} cmds
                  </span>
                  {cat.total_usage > 0 && <UsageBadge count={cat.total_usage} />}
                  <i className={`fas fa-chevron-down cmd-chevron${isOpen ? ' open' : ''}`}></i>
                </div>
                <div className="cmd-cat-desc">{cat.description}</div>
                <ul className={`cmd-list cmd-list-expandable${isOpen ? '' : ' collapsed'}`}>
                  {cmds.map(([name, info]) => (
                    <li className="cmd-item" key={name}>
                      <CopyBtn text={`/${name}`} />
                      <span className="cmd-name">/{name}</span>
                      <span className="cmd-desc">{info.desc}</span>
                      <span className="cmd-example">{info.example}</span>
                      <UsageBadge count={info.usage} />
                    </li>
                  ))}
                </ul>
              </div>
            )
          })}

          {filtered.length === 0 && (
            <div className="panel" style={{ gridColumn: '1 / -1', textAlign: 'center', padding: 40, color: 'var(--text-dim)' }}>
              No commands match "{search}"
            </div>
          )}
        </div>
      </section>
    </>
  )
}
