import { useState, useRef, useEffect } from 'react'
import { NavLink, Outlet } from 'react-router-dom'
import { DISCORD_INVITE, SUPPORT_SERVER, TOPGG_URL } from '../data/config'
import { useAuth } from '../hooks/AuthContext'
import { useDtemPrice } from '../hooks/useDtemPrice'
import { ConnectWalletButton } from './WalletConnectModal'

const PUBLIC_NAV = [
  { to: '/', icon: 'fas fa-home', label: 'Home' },
  { to: '/commands', icon: 'fas fa-terminal', label: 'Commands' },
  { to: '/mining', icon: 'fas fa-hammer', label: 'Mining' },
  { to: '/nfts', icon: 'fas fa-images', label: 'NFTs' },
  { to: '/explore', icon: 'fas fa-cubes', label: 'Explorer' },
  { to: '/leaderboards', icon: 'fas fa-trophy', label: 'Boards' },
]

const AUTH_NAV = [
  { to: '/embed-builder', icon: 'fas fa-edit', label: 'Embed Builder' },
]

const ADMIN_NAV = [
  { to: '/admin', icon: 'fas fa-shield-alt', label: 'Admin' },
]

const FALLBACK_ADMIN_IDS = [1005571216679112775, 1336351686167629967]

function UserMenu({ toolsItems = [] }) {
  const { user, authenticated, loading, login, logout } = useAuth()
  const [open, setOpen] = useState(false)
  const ref = useRef(null)

  useEffect(() => {
    const handler = e => { if (ref.current && !ref.current.contains(e.target)) setOpen(false) }
    document.addEventListener('mousedown', handler)
    return () => document.removeEventListener('mousedown', handler)
  }, [])

  if (loading) {
    return (
      <div className="btn-login-discord loading">
        <i className="fas fa-circle-notch fa-spin"></i> ...
      </div>
    )
  }

  if (!authenticated) {
    return (
      <button onClick={login} className="btn-login-discord">
        <i className="fab fa-discord"></i> Login
      </button>
    )
  }

  const u = user?.user || {}
  const avatarUrl = u.avatar_url

  return (
    <div className="user-menu-container" ref={ref}>
      <button className="user-menu-trigger" onClick={() => setOpen(!open)}>
        {avatarUrl
          ? <img src={avatarUrl} alt="" className="user-avatar-sm" />
          : <div className="user-avatar-sm user-avatar-fallback"><i className="fas fa-user"></i></div>
        }
        <span className="user-menu-name">{u.username}</span>
        <i className={`fas fa-chevron-down user-menu-chevron${open ? ' open' : ''}`}></i>
      </button>
      {open && (
        <div className="user-dropdown">
          <NavLink to="/dashboard" className="user-dropdown-item" onClick={() => setOpen(false)}>
            <i className="fas fa-wallet"></i> My Dashboard
          </NavLink>
          <NavLink to="/server-settings" className="user-dropdown-item" onClick={() => setOpen(false)}>
            <i className="fas fa-gear"></i> Server Settings
          </NavLink>

          {toolsItems.length > 0 && (
            <>
              <div className="user-dropdown-divider" />
              {toolsItems.map(n => (
                <NavLink key={n.to} to={n.to} className="user-dropdown-item" onClick={() => setOpen(false)}>
                  <i className={n.icon}></i> {n.label}
                </NavLink>
              ))}
            </>
          )}

          <div className="user-dropdown-divider" />
          <div className="user-dropdown-item user-dropdown-web3">
            <ConnectWalletButton />
          </div>

          <div className="user-dropdown-divider" />
          <button className="user-dropdown-item logout" onClick={() => { logout(); setOpen(false) }}>
            <i className="fas fa-sign-out-alt"></i> Logout
          </button>
        </div>
      )}
    </div>
  )
}

function MobileAuthButton({ onClose }) {
  const { user, authenticated, login, logout } = useAuth()
  if (!authenticated) {
    return (
      <button onClick={() => { login(); onClose() }} className="btn-login-discord" style={{ justifyContent: 'center', width: '100%', marginTop: 8 }}>
        <i className="fab fa-discord"></i> Login with Discord
      </button>
    )
  }
  const u = user?.user || {}
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 4, marginTop: 8, borderTop: '1px solid #0d1a2d', paddingTop: 12 }}>
      <NavLink to="/dashboard" className="nav-link" onClick={onClose}>
        <i className="fas fa-wallet"></i> My Wallet
      </NavLink>
      <NavLink to="/server-settings" className="nav-link" onClick={onClose}>
        <i className="fas fa-gear"></i> Server Settings
      </NavLink>
      <button onClick={() => { logout(); onClose() }} style={{ background: 'none', border: 'none', padding: '12px 0', color: 'var(--red)', fontFamily: 'var(--font-body)', fontSize: 14, fontWeight: 600, cursor: 'pointer', textAlign: 'left' }}>
        <i className="fas fa-sign-out-alt" style={{ marginRight: 6 }}></i> Logout ({u.username})
      </button>
    </div>
  )
}

export default function Layout() {
  const [mobileOpen, setMobileOpen] = useState(false)
  const { user, loading } = useAuth()
  const uid = Number(user?.user?.id)
  const isAdmin = user?.is_admin === true || FALLBACK_ADMIN_IDS.includes(uid)
  const navItems = [...PUBLIC_NAV]
  const toolsItems = isAdmin && !loading ? [...AUTH_NAV, ...ADMIN_NAV] : []
  const year = new Date().getFullYear()
  const { price: dtemPrice, change24: dtemChange } = useDtemPrice()
  const dtemChangeClass = (dtemChange ?? 0) >= 0 ? 'up' : 'down'
  const dtemChangeStr = `${(dtemChange ?? 0) >= 0 ? '+' : ''}${(dtemChange ?? 0).toFixed(1)}%`

  useEffect(() => {
    if (!mobileOpen) return undefined
    const previousOverflow = document.body.style.overflow
    const closeOnEscape = event => {
      if (event.key === 'Escape') setMobileOpen(false)
    }
    document.body.style.overflow = 'hidden'
    document.addEventListener('keydown', closeOnEscape)
    return () => {
      document.body.style.overflow = previousOverflow
      document.removeEventListener('keydown', closeOnEscape)
    }
  }, [mobileOpen])

  useEffect(() => {
    const closeOnDesktop = () => {
      if (window.innerWidth > 1024) setMobileOpen(false)
    }
    window.addEventListener('resize', closeOnDesktop)
    return () => window.removeEventListener('resize', closeOnDesktop)
  }, [])

  return (
    <>
      <div className="bg-particles" aria-hidden="true">
        <div className="bg-grid" />
        <div className="bg-orb bg-orb-one" />
        <div className="bg-orb bg-orb-two" />
        <div className="bg-noise" />
      </div>
      <header className="main-header">
        <div className="header-inner">
          <div className="header-left">
        <a href="/" className="logo-link" onClick={() => setMobileOpen(false)}>
          <img src="/logo.png" alt="DCORE" className="logo-img" />
          <div className="logo-text">
            <span className="logo-title">DCORE</span>
            <span className="logo-sub">DTEMPEST BOT</span>
          </div>
        </a>
          </div>
        <nav className="header-nav">
          {navItems.map(n => (
            <NavLink key={n.to} to={n.to} end={n.to === '/'} className={({ isActive }) => `nav-link${isActive ? ' active' : ''}`} onClick={() => setMobileOpen(false)}>
              <i className={n.icon}></i> {n.label}
            </NavLink>
          ))}
        </nav>
        <div className="header-right">
          {dtemPrice != null && (
            <div className="header-ticker" title="DTEM / USD Live Price">
              <span className="ticker-label">$DTEM</span>
              <span className="ticker-price">${dtemPrice < 0.01 ? dtemPrice.toFixed(6) : dtemPrice.toFixed(4)}</span>
              {dtemChange != null && (
                <span className={`ticker-change ${dtemChangeClass}`}>{dtemChangeStr}</span>
              )}
            </div>
          )}
          <UserMenu toolsItems={toolsItems} />
          <button
            type="button"
            className={`mobile-menu${mobileOpen ? ' active' : ''}`}
            onClick={() => setMobileOpen(open => !open)}
            aria-label={mobileOpen ? 'Close navigation menu' : 'Open navigation menu'}
            aria-expanded={mobileOpen}
            aria-controls="mobile-navigation"
          >
            <i className={`fas ${mobileOpen ? 'fa-xmark' : 'fa-bars'}`}></i>
          </button>
        </div>
        </div>
      </header>

      <button
        type="button"
        className={`mobile-nav-backdrop${mobileOpen ? ' open' : ''}`}
        onClick={() => setMobileOpen(false)}
        aria-label="Close navigation menu"
        tabIndex={mobileOpen ? 0 : -1}
      />
      <nav id="mobile-navigation" className={`mobile-nav${mobileOpen ? ' open' : ''}`} aria-label="Mobile navigation" aria-hidden={!mobileOpen}>
        <div className="mobile-nav-head">
          <div>
            <span className="mobile-nav-kicker">DCORE // NAVIGATION</span>
            <strong>COMMAND MENU</strong>
          </div>
          <span className="mobile-nav-status"><i /> ONLINE</span>
        </div>
        <div className="mobile-nav-links">
          {navItems.map((n, index) => (
            <NavLink key={n.to} to={n.to} end={n.to === '/'} className={({ isActive }) => `nav-link${isActive ? ' active' : ''}`} onClick={() => setMobileOpen(false)}>
              <span className="mobile-nav-index">{String(index + 1).padStart(2, '0')}</span>
              <i className={n.icon}></i>
              <span>{n.label}</span>
              <i className="fas fa-chevron-right mobile-nav-arrow"></i>
            </NavLink>
          ))}
          {toolsItems.map((n, tindex) => (
            <NavLink key={n.to} to={n.to} className={({ isActive }) => `nav-link${isActive ? ' active' : ''}`} onClick={() => setMobileOpen(false)}>
              <span className="mobile-nav-index">{String(navItems.length + tindex + 1).padStart(2, '0')}</span>
              <i className={n.icon}></i>
              <span>{n.label}</span>
              <i className="fas fa-chevron-right mobile-nav-arrow"></i>
            </NavLink>
          ))}
          <NavLink to="/dashboard" className={({ isActive }) => `nav-link${isActive ? ' active' : ''}`} onClick={() => setMobileOpen(false)}>
            <span className="mobile-nav-index">{String(navItems.length + toolsItems.length + 1).padStart(2, '0')}</span>
            <i className="fas fa-wallet"></i>
            <span>My Wallet</span>
            <i className="fas fa-chevron-right mobile-nav-arrow"></i>
          </NavLink>
        </div>
        <div className="mobile-nav-actions">
          <MobileAuthButton onClose={() => setMobileOpen(false)} />
          <a href={DISCORD_INVITE} target="_blank" rel="noopener" className="btn-discord" onClick={() => setMobileOpen(false)}>
            <i className="fab fa-discord"></i> Add to Server
          </a>
        </div>
      </nav>

      <main className="page-content">
        <div className="viewport-frame">
          <span className="frame-corner frame-corner-tl" />
          <span className="frame-corner frame-corner-tr" />
          <Outlet />
        </div>
      </main>

      <footer className="main-footer">
        <div className="footer-inner">
        <div className="footer-brand">
          <img src="/logo.png" alt="DTEMPEST" className="logo-img small" />
          <span>DTEMPEST v2.1</span>
        </div>
            <div className="footer-links">
                <a href={DISCORD_INVITE} target="_blank" rel="noopener"><i className="fab fa-discord"></i> Discord</a>
                <a href={TOPGG_URL} target="_blank" rel="noopener"><i className="fas fa-arrow-up"></i> Top.gg</a>
                <NavLink to="/docs"><i className="fas fa-book"></i> Docs</NavLink>
                <NavLink to="/changelog"><i className="fas fa-clipboard-list"></i> Changelog</NavLink>
                <NavLink to="/scammers"><i className="fas fa-flag"></i> Scam Alerts</NavLink>
                <NavLink to="/support"><i className="fas fa-life-ring"></i> Support</NavLink>
                <NavLink to="/terms"><i className="fas fa-file-contract"></i> Terms</NavLink>
                <NavLink to="/privacy"><i className="fas fa-user-shield"></i> Privacy</NavLink>
            </div>
          <div className="footer-copy">DTEMPEST Protocol &copy; {year}</div>
        </div>
      </footer>
    </>
  )
}
