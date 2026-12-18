import { Link } from 'react-router-dom'
import { DISCORD_INVITE, TOPGG_URL, STREAK_TIERS } from '../data/config'
import { Glyph } from '../components/Layout'
import LunarEffects from '../components/LunarEffects'
import { useApiStats } from '../hooks/useApi'
import { useApiCommands } from '../hooks/useApi'
import { useApi } from '../hooks/useApi'

const WEEKDAYS = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun']

function heatColor(v, max) {
  if (!v || max <= 0) return 'rgba(255,255,255,0.04)'
  const t = Math.min(1, v / max)
  return 'rgba(255, 161, 81, ' + (0.2 + 0.8*t) + ')'
}

function ActivityHeatmap() {
  const { data, loading } = useApi('/api/activity/heatmap', { interval: 60000 })

  if (loading && !data) return (
    <div className="panel" style={{ textAlign: 'center', padding: 40, color: 'var(--text-dim)' }}>
      <i className="fas fa-circle-notch fa-spin"></i> Loading activity data...
    </div>
  )

  if (!data) return null

  const grid = data.tx_grid || []
  const max = Math.max(1, ...grid.flat().map(Number))
  const dayTotals = grid.map(row => row.reduce((a, b) => a + (b || 0), 0))
  const hourTotals = Array.from({ length: 24 }, (_, h) => grid.reduce((a, row) => a + (row[h] || 0), 0))
  const maxDay = Math.max(1, ...dayTotals)
  const maxHour = Math.max(1, ...hourTotals)
  const cmdDaily = data.commands_daily || []
  const maxCmd = Math.max(1, ...cmdDaily.map(c => c.total || 0))

  return (
    <section>
      <div className="section-header">
        <div className="section-icon" style={{ background: '#dda77f15', color: 'var(--cyan)' }}><i className="fas fa-fire"></i></div>
        <div className="section-title">ACTIVITY HEATMAP</div>
        <div className="section-desc">LAST {data.days || 7} DAYS · COMMANDS & TRANSACTIONS</div>
      </div>

      <div className="grid-2" style={{ gap: 20 }}>
        <div className="panel">
          <div className="panel-title"><i className="fas fa-clock"></i> TRANSACTIONS BY HOUR × WEEKDAY</div>
          <div style={{ overflowX: 'auto' }}>
            <div style={{ display: 'grid', gridTemplateColumns: `44px repeat(24, 18px)`, gap: 3, minWidth: 520 }}>
              <div />
              {Array.from({ length: 24 }, (_, h) => (
                <div key={h} style={{ textAlign: 'center', fontFamily: 'var(--font-mono)', fontSize: 8, color: 'var(--text-dim)' }}>{h}</div>
              ))}
              {grid.map((row, d) => (
                <FragmentRow key={d} row={row} d={d} max={max} />
              ))}
            </div>
          </div>
          <div style={{ marginTop: 10, display: 'flex', alignItems: 'center', gap: 8, fontFamily: 'var(--font-mono)', fontSize: 10, color: 'var(--text-dim)' }}>
            <span>Less</span>
            {[0.05, 0.3, 0.5, 0.7, 1].map(t => (
              <span key={t} style={{ width: 16, height: 16, borderRadius: 4, background: heatColor(t * max, max), border: '1px solid #ffffff15', display: 'inline-block' }} />
            ))}
            <span>More</span>
            <span style={{ marginLeft: 'auto' }}>{data.total_txs || 0} transactions</span>
          </div>
        </div>

        <div className="panel">
          <div className="panel-title"><i className="fas fa-ranking-star"></i> PEAK ACTIVITY</div>
          <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
            <div>
              <div style={labelStyleInline}>TOP HOURS</div>
              <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8 }}>
                {(data.top_hours || []).map(h => (
                  <span key={h.hour} style={{ fontFamily: 'var(--font-mono)', fontSize: 11, padding: '6px 12px', borderRadius: 8, background: 'var(--bg-input)', border: '1px solid var(--border-dim)' }}>
                    🕐 <b style={{ color: 'var(--cyan)' }}>{String(h.hour).padStart(2, '0')}:00</b> · {h.total}
                  </span>
                ))}
              </div>
            </div>
            <div>
              <div style={labelStyleInline}>TOP DAYS</div>
              <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8 }}>
                {(data.top_days || []).map(d => (
                  <span key={d.weekday} style={{ fontFamily: 'var(--font-mono)', fontSize: 11, padding: '6px 12px', borderRadius: 8, background: 'var(--bg-input)', border: '1px solid var(--border-dim)' }}>
                    📅 <b style={{ color: 'var(--emerald)' }}>{WEEKDAYS[d.weekday]}</b> · {d.total}
                  </span>
                ))}
              </div>
            </div>
            <div>
              <div style={labelStyleInline}>HOURLY DISTRIBUTION</div>
              <div style={{ display: 'flex', alignItems: 'flex-end', gap: 3, height: 70 }}>
                {hourTotals.map((v, h) => (
                  <div key={h} title={`${h}:00 — ${v}`} style={{ flex: 1, background: heatColor(v, maxHour), borderRadius: '3px 3px 0 0', height: `${Math.max(4, (v / maxHour) * 100)}%`, minWidth: 4 }} />
                ))}
              </div>
            </div>
          </div>
        </div>
      </div>

      <div className="panel" style={{ marginTop: 20 }}>
        <div className="panel-title"><i className="fas fa-terminal"></i> COMMANDS PER DAY (LAST {cmdDaily.length} DAYS)</div>
        <div style={{ display: 'flex', alignItems: 'flex-end', gap: 8, height: 80 }}>
          {cmdDaily.map(c => (
            <div key={c.date} style={{ flex: 1, display: 'flex', flexDirection: 'column', alignItems: 'center', gap: 4 }}>
              <div style={{ width: '100%', background: 'linear-gradient(180deg, var(--gold), var(--magenta))', borderRadius: '4px 4px 0 0', height: `${Math.max(4, (c.total / maxCmd) * 100)}%`, minHeight: 4 }} title={`${c.date}: ${c.total}`} />
              <span style={{ fontFamily: 'var(--font-mono)', fontSize: 8, color: 'var(--text-dim)', whiteSpace: 'nowrap' }}>{c.date.slice(5)}</span>
            </div>
          ))}
        </div>
      </div>
    </section>
  )
}

function FragmentRow({ row, d, max }) {
  return (
    <>
      <div style={{ fontFamily: 'var(--font-mono)', fontSize: 9, color: 'var(--text-dim)', display: 'flex', alignItems: 'center' }}>{WEEKDAYS[d]}</div>
      {row.map((v, h) => (
        <div key={h} title={`${WEEKDAYS[d]} ${String(h).padStart(2, '0')}:00 — ${v}`} style={{ width: 18, height: 18, borderRadius: 4, background: heatColor(v, max), border: '1px solid #ffffff0a' }} />
      ))}
    </>
  )
}

const labelStyleInline = { fontFamily: 'var(--font-mono)', fontSize: 10, color: 'var(--text-dim)', letterSpacing: 1, marginBottom: 8 }

const shortcuts = [
  ['Wallet', 'Manage assets', '/dashboard#wallet'],
  ['Mining', 'Earn rewards', '/mining'],
  ['NFT market', 'Browse listings', '/nfts/market'],
  ['Leaderboards', 'View rankings', '/leaderboards'],
]

export default function Home() {
  const { data: stats, loading, refetch } = useApiStats()
  const { data: catalog } = useApiCommands()
  const popular = catalog?.top_commands?.slice(0, 5) || []
  const counts = [
    ['Wallets', stats?.total_users, 1],
    ['Transactions', stats?.total_transactions, 11],
    ['Blocks mined', stats?.total_blocks, 2],
    ['Miners today', stats?.active_miners, 9],
  ]

  return (
    <div className="orbit-home">
      <section className="orbit-hero">
        <LunarEffects />
        <h1>Your crypto hub</h1>
        <p>Manage your wallet, mine tokens and trade NFTs across your Discord community.</p>
        <div>
          <Link className="orbit-primary" to="/dashboard">Open dashboard <span>→</span></Link>
          <Link className="orbit-secondary" to="/commands"><Glyph index={5}/>Commands</Link>
        </div>
      </section>
      <section>
        <h2>Quick access</h2>
        <div className="orbit-shortcuts">
          {shortcuts.map(([label, note, url], index) => <Link key={url} to={url}>
            <span className="orbit-tool" aria-hidden="true" style={{backgroundPosition:
              (index % 2 * 100) + '% ' + (index > 1 ? 100 : 0) + '%'}}/>
            <div><strong>{label}</strong><small>{note}</small></div><span aria-hidden="true">↗</span>
          </Link>)}
        </div>
      </section>
      <div className="orbit-feed">
        <section>
          <h2>Network overview {stats?.timestamp && <small>Updated {new Date(stats.timestamp).toLocaleTimeString([], {hour:'2-digit',minute:'2-digit'})}</small>}</h2>
          {stats ? <div className="orbit-counts">{counts.map(([label, value, icon]) =>
            <div key={label}><Glyph index={icon}/>{label}<strong>{value?.toLocaleString() ?? '—'}</strong></div>
          )}</div> : <p role="status">{loading ? 'Loading network activity…' : <>Network data unavailable. <button onClick={refetch}>Retry</button></>}</p>}
        </section>
        <section>
          <h2>{popular.length ? 'Popular commands' : 'Command shortcuts'}<Link to="/commands">View all →</Link></h2>
          {(popular.length ? popular : [
            {command:'register',desc:'Create a wallet'}, {command:'balance',desc:'Check your portfolio'},
            {command:'mine',desc:'Start mining'}, {command:'tip',desc:'Send a tip'}, {command:'nft',desc:'Manage your collection'}
          ]).map(c => <Link className="orbit-row" key={c.command} to={'/commands?q=' + encodeURIComponent(c.command)}>
            <Glyph index={5}/><b>/{c.command}</b><span>{c.desc || c.total?.toLocaleString() + ' uses'}</span>
          </Link>)}
        </section>
      </div>
      <ActivityHeatmap />
      <div className="orbit-more">
        <Link to="/nfts/market">NFT stores ↗</Link><Link to="/nfts#raffles">Raffles ↗</Link>
        <Link to="/commands?q=ai">AI tools ↗</Link><Link to="/commands?q=ticket">Support tickets ↗</Link>
        <a href={TOPGG_URL} target="_blank" rel="noopener noreferrer">Vote on Top.gg ↗</a>
        <a href={DISCORD_INVITE} target="_blank" rel="noopener noreferrer">Add to Discord ↗</a>
      </div>
      <section>
        <div className="section-header">
          <div className="section-icon" style={{ background: '#e7bd8815', color: 'var(--gold)' }}><i className="fas fa-hammer"></i></div>
          <div className="section-title">MINING SYSTEM</div>
          <Link to="/mining" className="section-desc" style={{ textDecoration: 'none', color: 'var(--cyan)' }}>FULL DETAILS →</Link>
        </div>
        <div className="grid-2">
          <div className="panel">
            <div className="panel-title"><i className="fas fa-hammer"></i> HOW IT WORKS</div>
            <div style={{ fontSize: 14, color: 'var(--text-secondary)', lineHeight: 1.8 }}>
              <p>Use <code className="inline-code">/mine</code> every hour to earn token rewards. Each mine earns blocks and XP toward your next level.</p>
              <p style={{ marginTop: 12 }}>Build your <strong style={{ color: 'var(--orange)' }}>streak</strong> by mining daily — the longer your streak, the bigger your XP multiplier (up to 2x at 365 days).</p>
              <p style={{ marginTop: 12 }}>Use <code className="inline-code">/mine_upgrades</code> to upgrade your GPU, CPU, RAM and cooling with NOVO.</p>
              <p style={{ marginTop: 12 }}>Trigger rare <strong style={{ color: 'var(--magenta)' }}>Overclock</strong> events (3% chance) to gain 3 instant mining charges with no cooldown.</p>
            </div>
          </div>
          <div className="panel">
            <div className="panel-title"><i className="fas fa-medal"></i> RANKS & STREAKS</div>
            <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 10, marginTop: 4 }}>
              {[
                { name: 'Novice', level: 1, color: 'var(--text-secondary)' },
                { name: 'Miner', level: 5, color: 'var(--cyan)' },
                { name: 'Veteran', level: 10, color: 'var(--emerald)' },
                { name: 'Elite', level: 20, color: 'var(--gold)' },
                { name: 'Legend', level: 30, color: 'var(--magenta)' },
              ].map(r => (
                <div key={r.name} style={{ background: 'var(--bg-input)', border: '1px solid var(--border-dim)', borderRadius: 8, padding: '12px 14px', display: 'flex', alignItems: 'center', gap: 10 }}>
                  <span className="rank-tag" style={{ color: r.color, borderColor: r.color }}>{r.name}</span>
                  <span style={{ fontFamily: 'var(--font-mono)', fontSize: 10, color: 'var(--text-dim)' }}>Lv {r.level}+</span>
                </div>
              ))}
            </div>
        <div style={{ marginTop: 16, display: 'flex', flexWrap: 'wrap', gap: 8 }}>
          {STREAK_TIERS.map(s => (
            <span key={s.days} style={{ fontFamily: 'var(--font-mono)', fontSize: 11, padding: '4px 10px', borderRadius: 6, background: 'var(--bg-input)', border: '1px solid var(--border-dim)', color: 'var(--text-secondary)' }}>
              {s.emoji} {s.days}d → <span style={{ color: 'var(--emerald)' }}>{s.bonus}</span>
            </span>
          ))}
            </div>
          </div>
        </div>
      </section>

      <section>
        <div className="section-header">
          <div className="section-icon" style={{ background: '#cf9d9512', color: 'var(--magenta)' }}><i className="fab fa-discord"></i></div>
          <div className="section-title">GET STARTED</div>
          <div className="section-desc">3 EASY STEPS</div>
        </div>
        <div className="grid-3" style={{ gap: 20 }}>
          {[
            { step: '01', title: 'Add to Server', desc: 'Click "Add to Discord" and select your server. Review the requested permissions before authorizing DCORE.', icon: 'fab fa-discord', color: 'var(--accent)' },
            { step: '02', title: 'Register Wallet', desc: 'Use /register to create your wallet. Get a personal deposit address for each supported chain.', icon: 'fas fa-wallet', color: 'var(--violet)' },
            { step: '03', title: 'Start Earning', desc: 'Mine with /mine, claim /faucet rewards, /vote on Top.gg, or deposit tokens. Build your empire!', icon: 'fas fa-rocket', color: 'var(--gold)' },
          ].map(s => (
            <div key={s.step} className="get-started-card">
              <div className="get-started-step">PHASE {s.step}</div>
              <div className="get-started-icon" style={{ color: s.color }}><i className={s.icon}></i></div>
              <div className="get-started-title">{s.title}</div>
              <div className="get-started-desc">{s.desc}</div>
            </div>
          ))}
        </div>
      </section>
    </div>
  )
}
