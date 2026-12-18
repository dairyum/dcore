import { useState, useRef, useEffect } from 'react'
import { Link, NavLink, Outlet, useLocation, useNavigate } from 'react-router-dom'
import { DISCORD_INVITE, PARENT_BRAND, SUPPORT_SERVER, TOPGG_URL } from '../data/config'
import { useAuth } from '../hooks/AuthContext'
import { useNovoPrice } from '../hooks/useNovoPrice'
import { ConnectWalletButton } from './WalletConnectModal'

const NAV_GROUPS = [
  ['Workspace', [['/', 'Overview', 0], ['/dashboard', 'My dashboard', 9], ['/dashboard#wallet', 'Wallet', 1], ['/dashboard#activity', 'Activity', 11]]],
  ['Explore', [['/mining', 'Mining', 2], ['/nfts', 'My NFTs', 3], ['/nfts/market', 'NFT market', 3], ['/leaderboards', 'Leaderboards', 4], ['/commands', 'Commands', 5]]],
  ['Resources', [['/server-settings', 'Server settings', 7], ['/docs', 'Documentation', 6], ['/support', 'Support', 12], ['/status', 'System status', 8]]],
].map(([label, links]) => ({ label, items: links.map(([to, label, icon]) => ({to, label, icon})) }))

const pages = [...NAV_GROUPS.flatMap(group => group.items),
  {to:'/nfts#raffles',label:'NFT raffles',icon:4},
  {to:'/scammers',label:'Scam alerts',icon:10}, {to:'/changelog',label:'Changelog',icon:6}]

export function Glyph({ index }) {
  return <span aria-hidden="true" className="orbit-glyph" style={{backgroundPosition:
    (index % 4 * 100/3) + '% ' + (Math.floor(index / 4) * 100/3) + '%' }} />
}

function Launcher() {
  const dialog = useRef(null)
  const navigate = useNavigate()
  const [query, setQuery] = useState('')
  const matches = pages.filter(item => item.label.toLowerCase().includes(query.toLowerCase().trim()))
  function open() {
    setQuery('')
    dialog.current.showModal()
    dialog.current.querySelector('input').focus()
  }
  useEffect(() => {
    function shortcut(event) {
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'k') {
        event.preventDefault()
        open()
      }
    }
    window.addEventListener('keydown', shortcut)
    return () => window.removeEventListener('keydown', shortcut)
  }, [])
  const commandUrl = '/commands?q=' + encodeURIComponent(query.trim().replace(/^\//, ''))
  return <>
    <button className="orbit-search" onClick={open} aria-label="Search pages and commands">
      <Glyph index={13}/><span>Search pages and commands</span><kbd>Ctrl K</kbd>
    </button>
    <dialog ref={dialog} className="orbit-dialog" aria-label="Search" onClick={e => {
      if (e.target === dialog.current) dialog.current.close()
    }}>
      <div>
        <form onSubmit={e => { e.preventDefault(); dialog.current.close(); navigate(matches[0]?.to || commandUrl) }}>
          <input type="search" aria-label="Find a page or command" value={query} placeholder="Search pages or type /command"
            onChange={e => setQuery(e.target.value)} />
          <button type="button" onClick={() => dialog.current.close()}>Esc</button>
        </form>
        {matches.map(item => <Link key={item.to} to={item.to} onClick={() => dialog.current.close()}>
          <Glyph index={item.icon}/>{item.label}</Link>)}
        <Link to={commandUrl} onClick={() => dialog.current.close()}><Glyph index={5}/>Search commands {query}</Link>
      </div>
    </dialog>
  </>
}

function TaskLink({ item, location, onClick, section = false }) {
  const active = section ? item.to.split('#')[0] === location.pathname : item.to === location.pathname + location.hash
  return (
    <Link to={item.to} className={`task-link${active ? ' active' : ''}`}
      aria-current={active ? (location.hash && !section ? 'location' : 'page') : undefined} onClick={onClick}>
      <Glyph index={item.icon} /><span>{item.label}</span>
    </Link>
  )
}

const AUTH_NAV = [
  { to: '/embed-builder', icon: 'fas fa-edit', label: 'Embed Builder' },
]

const ADMIN_NAV = [
  { to: '/admin', icon: 'fas fa-shield-alt', label: 'Admin' },
]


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
  const isAdmin = user?.is_admin === true
  const location = useLocation()
  const mobileToggle = useRef(null)
  const mobileDrawer = useRef(null)
  const toolsItems = isAdmin && !loading ? [...AUTH_NAV, ...ADMIN_NAV] : []
  const year = new Date().getFullYear()
  const { price: novoPrice, change24: novoChange, live } = useNovoPrice()
  const novoChangeClass = (novoChange ?? 0) >= 0 ? 'up' : 'down'
  const novoChangeStr = `${(novoChange ?? 0) >= 0 ? '+' : ''}${(novoChange ?? 0).toFixed(1)}%`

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
    <div className="orbit-app">
      <aside className="orbit-rail">
        <Link to="/" className="orbit-brand"><img src="/orbit/mark.png" alt=""/>DCORE</Link>
        <nav aria-label="Main navigation">
          {NAV_GROUPS.map(group => <section key={group.label}>
            <h2>{group.label}</h2>
            {group.items.map(item => <TaskLink key={item.to} item={item} location={location}/>)}
          </section>)}
        </nav>
        <a className="orbit-invite" href={DISCORD_INVITE} target="_blank" rel="noopener noreferrer">
          <i className="fab fa-discord"/> Add to Discord <span>↗</span>
        </a>
      </aside>
      <header className="orbit-header">
        <Link to="/" className="orbit-brand"><img src="/orbit/mark.png" alt=""/>DCORE</Link>
        <strong>{pages.find(item => item.to === location.pathname + location.hash)?.label
          || location.pathname.split('/')[1].replaceAll('-', ' ') || 'Overview'}</strong>
        <Launcher/>
        <div className="header-right">
          {live && novoPrice != null && (
            <div className="header-ticker" title="NOVO / USD Live Price">
              <span className="ticker-label">$NOVO</span>
              <span className="ticker-price">${novoPrice < 0.01 ? novoPrice.toFixed(6) : novoPrice.toFixed(4)}</span>
              {novoChange != null && (
                <span className={`ticker-change ${novoChangeClass}`}>{novoChangeStr}</span>
              )}
            </div>
          )}
          <UserMenu toolsItems={toolsItems} />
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
              {toolsItems.map(item => <TaskLink key={item.to} item={{ ...item, icon: item.to === '/admin' ? 10 : 5 }}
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
        <TaskLink item={{ to: '/', icon: 0, label: 'Home' }} location={location} onClick={() => setMobileOpen(false)} />
        <TaskLink item={{ to: '/dashboard#wallet', icon: 1, label: 'Wallet' }} location={location} section onClick={() => setMobileOpen(false)} />
        <TaskLink item={{ to: '/nfts/market', icon: 3, label: 'Market' }} location={location} section onClick={() => setMobileOpen(false)} />
        <button type="button" ref={mobileToggle} className="task-link" aria-expanded={mobileOpen}
          aria-controls="mobile-navigation" onClick={() => setMobileOpen(open => !open)}>
          <b aria-hidden="true">{mobileOpen ? "×" : "•••"}</b><span>More</span>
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
            <img src="/orbit/mark.png" alt="" className="orbit-footer-mark" />
            <span>Powered by <a className="orbit-credit" href="https://novo-digital.nl/" target="_blank" rel="noopener noreferrer">{PARENT_BRAND}</a></span>
            <span className="footer-copy">&copy; {year}</span>
          </div>
          <nav className="footer-links" aria-label="Footer">
            <a href={SUPPORT_SERVER} target="_blank" rel="noopener noreferrer"><i className="fab fa-discord" aria-hidden="true"></i> NovoPangea Discord</a>
            <a href={TOPGG_URL} target="_blank" rel="noopener"><i className="fas fa-arrow-up"></i> Top.gg</a>
            <NavLink to="/docs"><i className="fas fa-book"></i> Docs</NavLink>
            <NavLink to="/changelog"><i className="fas fa-clipboard-list"></i> Changelog</NavLink>
            <NavLink to="/scammers"><i className="fas fa-flag"></i> Scam Alerts</NavLink>
            <NavLink to="/support"><i className="fas fa-life-ring"></i> Support</NavLink>
            <NavLink to="/status"><i className="fas fa-signal"></i> Status</NavLink>
            <NavLink to="/terms"><i className="fas fa-file-contract"></i> Terms</NavLink>
            <NavLink to="/privacy"><i className="fas fa-user-shield"></i> Privacy</NavLink>
          </nav>
        </div>
      </footer>
    </div>
  )
}
