import { Link } from 'react-router-dom'
import { DISCORD_INVITE, TOPGG_URL, STREAK_TIERS } from '../data/config'
import { useDtemPrice } from '../hooks/useDtemPrice'
import { useApiStats } from '../hooks/useApi'
import { useApiCommands } from '../hooks/useApi'
import { useApi } from '../hooks/useApi'

const WEEKDAYS = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun']

function heatColor(v, max) {
  if (!v || max <= 0) return 'rgba(255,255,255,0.04)'
  const t = Math.min(1, v / max)
  if (t < 0.2) return 'rgba(0,212,255,0.16)'
  if (t < 0.4) return 'rgba(0,212,255,0.42)'
  if (t < 0.6) return 'rgba(0,255,136,0.55)'
  if (t < 0.8) return 'rgba(255,215,0,0.7)'
  return 'rgba(255,51,85,0.85)'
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
        <div className="section-icon" style={{ background: '#00bfff15', color: 'var(--cyan)' }}><i className="fas fa-fire"></i></div>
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

const features = [
  { image: '/features/feature_mining.png', emoji: '⛏️', title: 'Mining System', desc: 'Mine blocks every hour, earn token rewards, climb streaks for XP bonuses, buy upgrades and boost your earnings. 5 ranks from Novice to Legend.', link: '/mining', icon: 'fas fa-hammer', color: 'var(--gold)' },
  { image: '/features/feature_wallet.png', emoji: '💎', title: 'Multi-Chain Wallet', desc: 'Deposit, withdraw and hold tokens across 14 blockchains (TRON, TON, DOGE, Lightning, EVM, Solana, WAX). All balances in one place with live USD values.', link: '/commands', icon: 'fas fa-wallet', color: 'var(--cyan)' },
  { image: '/features/feature_economy.png', emoji: '🪙', title: 'Token Economy', desc: 'Tip users, claim faucet rewards, vote on Top.gg for bonuses, and participate in airdrops. A full crypto economy inside Discord & Telegram.', link: '/commands', icon: 'fas fa-coins', color: 'var(--emerald)' },
  { image: '/features/feature_ai.png', emoji: '🤖', title: 'AI & Image Generation', desc: 'Chat with DCORE AI, generate images with multiple models, and use the Arcee AI chatbot. Powered by cutting-edge AI models.', link: '/commands', icon: 'fas fa-robot', color: 'var(--magenta)' },
  { image: '/features/feature_community.png', emoji: '💬', title: 'Community Tools', desc: 'Create polls, submit suggestions, report users, and send styled announcements. Full moderation and community toolkit.', link: '/commands', icon: 'fas fa-comments', color: 'var(--purple)' },
  { image: '/features/feature_tickets.png', emoji: '🎫', title: 'Support Tickets', desc: 'Open support ticket channels, add or remove members, and get help directly in your server. Organized and efficient support flow.', link: '/commands', icon: 'fas fa-ticket', color: 'var(--orange)' },
]

export default function Home() {
  const { price: dtemPrice, change24: dtemChange, live } = useDtemPrice()
  const { data: stats } = useApiStats()
  const { data: cmdData } = useApiCommands()
  const changeClass = (dtemChange ?? 0) >= 0 ? 'up' : 'down'
  const changeStr = `${(dtemChange ?? 0) >= 0 ? '+' : ''}${(dtemChange ?? 0).toFixed(2)}%`
  const sections = cmdData?.sections || {}
  const totalCmds = Object.values(sections).reduce((s, c) => s + Object.keys(c.commands).length, 0)

  return (
    <>
      <section className="dc-hero">
        <div className="dc-hero-main">
          <h1 className="dc-hero-wordmark" aria-label="DCORE.">
            {'DCORE'.split('').map((char, index) => (
              <span key={index} className="dc-char" style={{ '--char-i': index }}>
                {char}
              </span>
            ))}
            <span className="dc-char dc-glow-dot" style={{ '--char-i': 5 }}>.</span>
          </h1>

          <p className="dc-hero-lede">
            A multi-chain operating layer for <em>Discord</em>, <em>Telegram</em> and <em>Reddit</em> &mdash; wallets, mining, tips and AI in one sovereign system.
          </p>

          <div className="dc-hero-cta">
            <a href={DISCORD_INVITE} target="_blank" rel="noopener noreferrer" className="btn-primary">
              <i className="fab fa-discord"></i> Add to Discord
            </a>
            <Link to="/dashboard" className="btn-secondary">
              <i className="fas fa-arrow-right"></i> Open Dashboard
            </Link>
          </div>

          <div className="dc-hero-links">
            <Link to="/commands">COMMANDS</Link>
            <span>/</span>
            <a href={TOPGG_URL} target="_blank" rel="noopener noreferrer">VOTE</a>
          </div>
        </div>

        <div className="dc-hero-figure">
          <figure className="dc-hero-portrait">
            <img src="/hero.png" alt="DCORE Sovereign Mascot" />
          </figure>
          <div className="dc-hero-spec">
            <div className="dc-spec-row">
              <span>NETWORKS</span>
              <b>14</b>
            </div>
            <div className="dc-spec-row">
              <span>COMMANDS</span>
              <b>{totalCmds || '159'}</b>
            </div>
            <div className="dc-spec-row">
              <span>DTEM</span>
              <b>${(dtemPrice ?? 0).toFixed(6)}</b>
            </div>
            <div className="dc-spec-row">
              <span>24H</span>
              <b className={changeClass}>{changeStr}</b>
            </div>
          </div>
        </div>
      </section>

      <section className="why-dtempest-section">
        <div className="why-header">
          <div className="why-glitch-line" />
          <h2 className="why-title">WHY <span className="why-accent">DTEMPEST</span>?</h2>
          <p className="why-subtitle">The only Discord bot you need for crypto, mining, AI and community tools</p>
          <div className="why-glitch-line" />
        </div>
        <div className="why-grid">
          {features.map((f, i) => (
            <Link to={f.link} key={i} className="why-card" style={{ '--card-color': f.color, animationDelay: `${i * 0.08}s` }}>
              <div className="why-card-scanline" />
              <div className="why-card-visual">
                <img src={f.image} alt={f.title} className="why-card-img" loading="lazy" />
              </div>
              <div className="why-card-head">
                <div className="why-card-icon-ring">
                  <i className={f.icon}></i>
                </div>
                <div className="why-card-title">{f.title}</div>
              </div>
              <div className="why-card-desc">{f.desc}</div>
              <div className="why-card-cta"><span>EXPLORE</span><i className="fas fa-chevron-right"></i></div>
              <div className="why-card-corner tl" />
              <div className="why-card-corner tr" />
              <div className="why-card-corner bl" />
              <div className="why-card-corner br" />
            </Link>
          ))}
        </div>
      </section>

      <section>
        <div className="section-header">
          <div className="section-icon" style={{ background: '#ffd70015', color: 'var(--gold)' }}><i className="fas fa-hammer"></i></div>
          <div className="section-title">MINING SYSTEM</div>
          <Link to="/mining" className="section-desc" style={{ textDecoration: 'none', color: 'var(--cyan)' }}>FULL DETAILS →</Link>
        </div>
        <div className="grid-2">
          <div className="panel">
            <div className="panel-title"><i className="fas fa-hammer"></i> HOW IT WORKS</div>
            <div style={{ fontSize: 14, color: 'var(--text-secondary)', lineHeight: 1.8 }}>
              <p>Use <code className="inline-code">/mine</code> every hour to earn token rewards. Each mine earns blocks and XP toward your next level.</p>
              <p style={{ marginTop: 12 }}>Build your <strong style={{ color: 'var(--orange)' }}>streak</strong> by mining daily — the longer your streak, the bigger your XP multiplier (up to 2x at 365 days).</p>
              <p style={{ marginTop: 12 }}>Purchase <strong style={{ color: 'var(--cyan)' }}>upgrades</strong> like Mining Efficiency, Speed, Luck, XP Boost and Auto Miner to maximize your earnings.</p>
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

      <ActivityHeatmap />

      <section>
        <div className="section-header">
          <div className="section-icon" style={{ background: '#ff00aa12', color: 'var(--magenta)' }}><i className="fab fa-discord"></i></div>
          <div className="section-title">GET STARTED</div>
          <div className="section-desc">3 EASY STEPS</div>
        </div>
        <div className="grid-3" style={{ gap: 20 }}>
          {[
            { step: '01', title: 'Add to Server', desc: 'Click "Add to Discord" and select your server. DTEMPEST needs minimal permissions to get started.', icon: 'fab fa-discord', color: 'var(--accent)' },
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
    </>
  )
}
