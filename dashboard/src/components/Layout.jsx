import { useState, useRef, useEffect } from 'react'
import { Link, NavLink, Outlet, useLocation } from 'react-router-dom'
import { DISCORD_INVITE, PARENT_BRAND, SUPPORT_SERVER, TOPGG_URL } from '../data/config'
import { useAuth } from '../hooks/AuthContext'
import { useDtemPrice } from '../hooks/useDtemPrice'
import { ConnectWalletButton } from './WalletConnectModal'

const NAV_GROUPS = [
  { label: 'Account', icon: 'fa-wallet', items: [
    { to: '/dashboard', label: 'Overview', icon: 'fa-chart-pie' },
    { to: '/dashboard#wallet', label: 'Wallet', icon: 'fa-wallet' },
    { to: '/dashboard#activity', label: 'Activity', icon: 'fa-clock' },
  ] },
  { label: 'NFTs', icon: 'fa-images', items: [
    { to: '/nfts', label: 'Inventory', icon: 'fa-images' },
    { to: '/nfts#stores', label: 'Stores', icon: 'fa-store' },
    { to: '/nfts#raffles', label: 'Raffles', icon: 'fa-ticket' },
  ] },
  { label: 'Community', icon: 'fa-users', items: [
    { to: '/commands', label: 'Commands', icon: 'fa-terminal' },
    { to: '/server-settings', label: 'Server settings', icon: 'fa-sliders' },
    { to: '/support', label: 'Support', icon: 'fa-life-ring' },
    { to: '/status', label: 'Status', icon: 'fa-signal' },
    { to: '/mining', label: 'Mining', icon: 'fa-hammer' },
    { to: '/leaderboards', label: 'Leaderboards', icon: 'fa-trophy' },
  ] },
]

function TaskLink({ item, location, onClick, section = false }) {
  const active = section ? item.to.split('#')[0] === location.pathname : item.to === location.pathname + location.hash
  return (
    <Link to={item.to} className={`task-link${active ? ' active' : ''}`}
      aria-current={active ? (location.hash && !section ? 'location' : 'page') : undefined} onClick={onClick}>
      <i className={`fas ${item.icon}`} aria-hidden="true" /><span>{item.label}</span>
    </Link>
  )
}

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
  const location = useLocation()
  const desktopNav = useRef(null)
  const mobileToggle = useRef(null)
  const mobileDrawer = useRef(null)
  const toolsItems = isAdmin && !loading ? [...AUTH_NAV, ...ADMIN_NAV] : []
  const year = new Date().getFullYear()
  const { price: dtemPrice, change24: dtemChange } = useDtemPrice()
  const dtemChangeClass = (dtemChange ?? 0) >= 0 ? 'up' : 'down'
  const dtemChangeStr = `${(dtemChange ?? 0) >= 0 ? '+' : ''}${(dtemChange ?? 0).toFixed(1)}%`

  useEffect(() => {
    if (!mobileOpen) return undefined
    const previousOverflow = document.body.style.overflow
    const closeOnEscape = event => {
      if (event.key === 'Escape') {
        setMobileOpen(false)
        mobileToggle.current?.focus()
      }
    }
    document.body.style.overflow = 'hidden'
    mobileDrawer.current?.focus()
    document.addEventListener('keydown', closeOnEscape)
    return () => {
      document.body.style.overflow = previousOverflow
      document.removeEventListener('keydown', closeOnEscape)
    }
  }, [mobileOpen])

  useEffect(() => {
    const closeOnDesktop = () => {
      if (window.innerWidth > 1080) setMobileOpen(false)
    }
    window.addEventListener('resize', closeOnDesktop)
    return () => window.removeEventListener('resize', closeOnDesktop)
  }, [])

  useEffect(() => {
    const close = event => {
      if (!desktopNav.current?.contains(event.target)) {
        desktopNav.current?.querySelectorAll('details[open]').forEach(item => { item.open = false })
      }
    }
    document.addEventListener('pointerdown', close)
    return () => document.removeEventListener('pointerdown', close)
  }, [])

  useEffect(() => {
    const id = location.hash.slice(1)
    if (!id) {
      window.scrollTo(0, 0)
      return
    }
    const scrollToSection = () => {
      const section = document.getElementById(id)
      if (!section) return false
      section.scrollIntoView({ block: 'start' })
      return true
    }
    if (scrollToSection()) return
    const observer = new MutationObserver(() => {
      if (scrollToSection()) observer.disconnect()
    })
    observer.observe(document.querySelector('main.page-content'), { childList: true, subtree: true })
    return () => observer.disconnect()
  }, [location.key, location.hash])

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
            <span className="logo-sub">{PARENT_BRAND}</span>
          </div>
        </a>
          </div>
        <nav ref={desktopNav} className="header-nav task-nav" aria-label="Main navigation">
          {NAV_GROUPS.map(group => (
            <details key={group.label} name="dcore-navigation" className="task-nav-group"
              onBlur={event => { if (!event.currentTarget.contains(event.relatedTarget)) event.currentTarget.open = false }}
              onKeyDown={event => {
                if (event.key === 'Escape' && event.currentTarget.open) {
                  event.currentTarget.open = false
                  event.currentTarget.querySelector('summary').focus()
                }
              }}>
              <summary className={group.items.some(item => item.to.split('#')[0] === location.pathname) ? 'active' : undefined}>
                <i className={`fas ${group.icon}`} aria-hidden="true" /> {group.label}
                <i className="fas fa-chevron-down task-chevron" aria-hidden="true" />
              </summary>
              <div className="task-dropdown">
                {group.items.map(item => <TaskLink key={item.to} item={item} location={location}
                  onClick={event => { event.currentTarget.closest('details').open = false }} />)}
              </div>
            </details>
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
      <nav ref={mobileDrawer} tabIndex={-1} id="mobile-navigation"
        className={`mobile-nav${mobileOpen ? ' open' : ''}`} aria-label="More navigation" hidden={!mobileOpen}>
        <div className="mobile-nav-head"><strong>Explore DCORE</strong></div>
        <div className="mobile-nav-links">
          {NAV_GROUPS.map(group => (
            <section className="mobile-task-group" key={group.label} aria-label={group.label}>
              <h2>{group.label}</h2>
              {group.items.map(item => <TaskLink key={item.to} item={item} location={location}
                onClick={() => setMobileOpen(false)} />)}
            </section>
          ))}
          {toolsItems.length > 0 && (
            <section className="mobile-task-group" aria-label="Tools">
              <h2>Tools</h2>
              {toolsItems.map(item => <TaskLink key={item.to} item={{ ...item, icon: item.icon.replace('fas ', '') }}
                location={location} onClick={() => setMobileOpen(false)} />)}
            </section>
          )}
        </div>
        <div className="mobile-nav-actions">
          <MobileAuthButton onClose={() => setMobileOpen(false)} />
          <a href={DISCORD_INVITE} target="_blank" rel="noopener" className="btn-discord" onClick={() => setMobileOpen(false)}>
            <i className="fab fa-discord"></i> Add to Server
          </a>
        </div>
      </nav>

      <nav className="mobile-quick-nav" aria-label="Quick navigation">
        <TaskLink item={{ to: '/', icon: 'fa-home', label: 'Home' }} location={location} onClick={() => setMobileOpen(false)} />
        <TaskLink item={{ to: '/dashboard#wallet', icon: 'fa-wallet', label: 'Wallet' }} location={location} section onClick={() => setMobileOpen(false)} />
        <TaskLink item={{ to: '/nfts', icon: 'fa-images', label: 'NFTs' }} location={location} section onClick={() => setMobileOpen(false)} />
        <button type="button" ref={mobileToggle} className="task-link" aria-expanded={mobileOpen}
          aria-controls="mobile-navigation" onClick={() => setMobileOpen(open => !open)}>
          <i className={`fas ${mobileOpen ? 'fa-xmark' : 'fa-ellipsis'}`} aria-hidden="true" /><span>More</span>
        </button>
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
          <img src="/logo.png" alt="" className="logo-img small" />
          <span>DCORE · Part of {PARENT_BRAND}</span>
        </div>
            <div className="footer-links">
                <a href={DISCORD_INVITE} target="_blank" rel="noopener"><i className="fab fa-discord"></i> Discord</a>
                <a href={TOPGG_URL} target="_blank" rel="noopener"><i className="fas fa-arrow-up"></i> Top.gg</a>
                <NavLink to="/docs"><i className="fas fa-book"></i> Docs</NavLink>
                <NavLink to="/changelog"><i className="fas fa-clipboard-list"></i> Changelog</NavLink>
                <NavLink to="/scammers"><i className="fas fa-flag"></i> Scam Alerts</NavLink>
                <NavLink to="/support"><i className="fas fa-life-ring"></i> Support</NavLink>
                <a href={SUPPORT_SERVER} target="_blank" rel="noopener noreferrer">NovoPangea Discord</a>
                <NavLink to="/status"><i className="fas fa-signal"></i> Status</NavLink>
                <NavLink to="/terms"><i className="fas fa-file-contract"></i> Terms</NavLink>
                <NavLink to="/privacy"><i className="fas fa-user-shield"></i> Privacy</NavLink>
            </div>
          <div className="footer-copy">DTEMPEST Protocol &copy; {year}</div>
        </div>
      </footer>
    </>
  )
}
