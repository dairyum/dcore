import { Link } from 'react-router-dom'
import { DISCORD_INVITE } from '../data/config'

function fakeHash() {
  const chars = '0123456789abcdef'
  let out = ''
  for (let i = 0; i < 64; i++) out += chars[Math.floor(Math.random() * chars.length)]
  return out
}

const links = [
  { to: '/', icon: 'fas fa-house', label: 'Home' },
  { to: '/commands', icon: 'fas fa-terminal', label: 'Commands' },
  { to: '/explore', icon: 'fas fa-cubes', label: 'Explorer' },
  { to: '/support', icon: 'fas fa-life-ring', label: 'Support' },
]

export default function NotFound() {
  return (
    <>
      <div className="page-hero" style={{ textAlign: 'center' }}>
        <div style={{
          fontFamily: 'var(--font-display)', fontWeight: 800, letterSpacing: '-0.03em',
          fontSize: 'clamp(64px, 14vw, 140px)', lineHeight: 1, color: 'var(--text-primary)',
          opacity: 0.92,
        }}>
          404
        </div>
        <h1 className="page-title" style={{ marginTop: 4 }}>BLOCK NOT FOUND</h1>
        <p className="page-subtitle" style={{ margin: '12px auto 0', maxWidth: '48ch' }}>
          This path isn't part of the chain — no page, transaction or block matches that address.
        </p>
      </div>

      <div className="panel" style={{ maxWidth: 640, margin: '0 auto', textAlign: 'center' }}>
        <div style={{
          fontFamily: 'var(--font-mono)', fontSize: 12, color: 'var(--text-dim)',
          wordBreak: 'break-all', padding: '14px 16px', background: 'var(--bg-input)',
          border: '1px solid var(--border-dim)', borderRadius: 8, marginBottom: 24,
        }}>
          <span style={{ color: 'var(--red)' }}>lookup_failed</span>
          {' :: hash '}
          {fakeHash()}
        </div>

        <div style={{ display: 'flex', flexWrap: 'wrap', justifyContent: 'center', gap: 10, marginBottom: 22 }}>
          {links.map(l => (
            <Link key={l.to} to={l.to} className="btn-secondary" style={{ fontSize: 13, padding: '9px 18px' }}>
              <i className={l.icon}></i> {l.label}
            </Link>
          ))}
        </div>

        <a href={DISCORD_INVITE} target="_blank" rel="noopener noreferrer" className="btn-primary" style={{ fontSize: 13, padding: '10px 22px' }}>
          <i className="fab fa-discord"></i> Add DCORE to Discord
        </a>
      </div>
    </>
  )
}
