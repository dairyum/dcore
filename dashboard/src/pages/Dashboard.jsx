import { Component, lazy, Suspense, useEffect, useMemo, useRef, useState } from 'react'
import LunarEffects, { SatelliteHero } from '../components/LunarEffects'
import { useAuth } from '../hooks/AuthContext'
import { useApi } from '../hooks/useApi'
import { useWeb3Wallet } from '../hooks/useWeb3Wallet'
import { WalletConnectModal } from '../components/WalletConnectModal'
const rankColors = { Novice: '#6b82a6', Miner: '#ffa565', Veteran: '#8acaab', Elite: '#e7bd88', Legend: '#cf9d95' }

function StatCard({ icon, value, label, color, sub }) {
  return (
    <div className={`stat-card ${color}`}>
      <div className="stat-icon"><i className={icon}></i></div>
      <div className="stat-value">{value}</div>
      <div className="stat-label">{label}</div>
      {sub && <div style={{ fontFamily: 'var(--font-mono)', fontSize: 9, color: 'var(--text-dim)', marginTop: 4 }}>{sub}</div>}
    </div>
  )
}

function tokenIcon(b) {
  if (b?.icon_url) return b.icon_url
  const m = /^<(a)?:([\w]+):(\d+)>$/.exec(String(b?.emoji || ''))
  if (m) return `https://cdn.discordapp.com/emojis/${m[3]}.${m[1] ? 'gif' : 'png'}`
  return null
}

function BalanceRow({ b }) {
  const icon = tokenIcon(b)
  return (
    <div className="vault-item">
      <span className="vault-emoji">
        {icon ? <img src={icon} alt={b.symbol} className="vault-logo" loading="lazy" /> : (String(b.emoji || b.symbol?.slice(0,1) || ''))}
      </span>
      <span className="vault-symbol">{String(b.symbol ?? '')}</span>
      <span className="vault-amount">{Number(b.amount || 0).toFixed(b.precision || 6)}</span>
      <span style={{ fontFamily: 'var(--font-mono)', fontSize: 11, color: 'var(--emerald)', minWidth: 70, textAlign: 'right' }}>
        ${Number(b.usd_value || 0).toFixed(4)}
      </span>
      <span className="vault-chain">{String(b.blockchain ?? '')}</span>
    </div>
  )
}

function TxRow({ tx }) {
  const typeClass = {
    deposit: 'tx-type-deposit', withdraw: 'tx-type-withdraw',
    tip: 'tx-type-tip', mine: 'tx-type-mine', airdrop: 'tx-type-airdrop',
  }[tx.type] || ''
  const typeLabels = { deposit: 'DEPOSIT', withdraw: 'WITHDRAW', tip: 'TIP', mine: 'MINE', airdrop: 'AIRDROP', faucet: 'FAUCET', vote: 'VOTE' }
  const timeStr = tx.timestamp ? new Date(tx.timestamp).toLocaleDateString('en', { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' }) : ''
  return (
    <div className="tx-feed-item">
      <span className={`tx-type-badge ${typeClass}`}>{typeLabels[tx.type] || String(tx.type ?? '').toUpperCase()}</span>
      <span className="tx-amount">{Number(tx.amount || 0).toFixed(4)} {String(tx.token ?? '')}</span>
      {tx.recipient_id && <span style={{ fontFamily: 'var(--font-mono)', fontSize: 10, color: 'var(--magenta)' }}>→ {String(tx.recipient_id)}</span>}
      <span className="tx-time">{timeStr}</span>
    </div>
  )
}

function MiningPanel({ mining, upgradeDefs }) {
  if (!mining) return (
    <div className="panel" style={{ textAlign: 'center', padding: 40, color: 'var(--text-dim)' }}>
      <i className="fas fa-hammer" style={{ fontSize: 32, marginBottom: 12, display: 'block' }}></i>
      <p>No mining data yet. Use <code className="inline-code">/mine</code> in Discord to start mining!</p>
    </div>
  )
  const upgrades = mining.upgrades || {}
  return (
    <>
      <div className="stats-row" style={{ gridTemplateColumns: 'repeat(auto-fit,minmax(130px,1fr))' }}>
        <StatCard icon="fas fa-cube" value={(mining.total_blocks || 0).toLocaleString()} label="Total Blocks" color="gold" />
        <StatCard icon="fas fa-fire" value={`${mining.streak || 0}d`} label="Streak" color="emerald" sub={`max: ${mining.max_streak || 0}d`} />
        <StatCard icon="fas fa-coins" value={(mining.total_earned || 0).toLocaleString()} label="Total Earned" color="cyan" />
      </div>
      {upgradeDefs && Object.keys(upgradeDefs).length > 0 && (
        <div className="panel">
          <div className="panel-title"><i className="fas fa-arrow-up"></i> YOUR UPGRADES</div>
          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit,minmax(140px,1fr))', gap: 12 }}>
            {Object.entries(upgradeDefs).map(([key, def]) => {
              const lvl = upgrades[key] || 0
              const pct = (lvl / def.max_level) * 100
              return (
                <div key={key} style={{ background: 'var(--bg-input)', border: '1px solid var(--border-dim)', borderRadius: 8, padding: 14 }}>
                  <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 8 }}>
                    <span style={{ fontSize: 16 }}>{def.emoji}</span>
                    <span style={{ fontFamily: 'var(--font-mono)', fontSize: 11, color: 'var(--text-secondary)', letterSpacing: 0.5 }}>{def.name}</span>
                  </div>
                  <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                    <div className="upgrade-bar-track" style={{ flex: 1 }}>
                      <div className="upgrade-bar-fill" style={{ width: `${pct}%` }}></div>
                    </div>
                    <span style={{ fontFamily: 'var(--font-display)', fontSize: 12, fontWeight: 700, color: 'var(--cyan)' }}>Lv{lvl}</span>
                  </div>
                  <div style={{ fontFamily: 'var(--font-mono)', fontSize: 9, color: 'var(--text-dim)', marginTop: 4 }}>MAX {def.max_level}</div>
                </div>
              )
            })}
          </div>
        </div>
      )}
    </>
  )
}

function ProgressPanel() {
  const { authenticated } = useAuth()
  const { data, loading } = useApi(authenticated ? '/api/user/progress' : null, { interval: 60000 })

  if (loading && !data) return null
  if (!data) return null

  const level = data.level || {}
  const mining = data.mining || {}
  const stats = data.stats || {}
  const goals = data.goals || []
  const topCommands = data.top_commands || []
  const maxCmd = Math.max(1, ...topCommands.map(c => c.count))

  const GoalCard = ({ goal }) => (
    <div style={{ background: 'var(--bg-input)', border: '1px solid var(--border-dim)', borderRadius: 10, padding: 14 }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 8 }}>
        <i className={goal.icon} style={{ color: goal.color, width: 18, textAlign: 'center' }}></i>
        <span style={{ fontFamily: 'var(--font-display)', fontSize: 12, fontWeight: 700, color: 'var(--text-primary)', letterSpacing: 0.5 }}>{goal.title}</span>
      </div>
      <div className="upgrade-bar-track" style={{ height: 8 }}>
        <div className="upgrade-bar-fill" style={{ width: `${goal.progress}%`, background: goal.color }}></div>
      </div>
      <div style={{ marginTop: 6, fontFamily: 'var(--font-mono)', fontSize: 9, color: 'var(--text-dim)', letterSpacing: 1 }}>{goal.detail}</div>
    </div>
  )

  return (
    <section style={{ marginTop: 24 }}>
      <div className="section-header">
        <div className="section-icon" style={{ background: '#ffa56512', color: 'var(--cyan)' }}><i className="fas fa-chart-simple"></i></div>
        <div className="section-title">MY PROGRESSION</div>
        <div className="section-desc">LEVEL · STREAK · COMMANDS · GOALS</div>
      </div>

      <div className="grid-2" style={{ gap: 20 }}>
        <div className="panel">
          <div className="panel-title"><i className="fas fa-level-up-alt" style={{ color: 'var(--cyan)' }}></i> LEVEL {level.level} — {level.rank}</div>
          <div className="upgrade-bar-track" style={{ height: 12 }}>
            <div className="upgrade-bar-fill" style={{ width: `${level.progress_pct}%`, background: 'linear-gradient(90deg, var(--cyan), var(--emerald))' }}></div>
          </div>
          <div style={{ display: 'flex', justifyContent: 'space-between', marginTop: 8, fontFamily: 'var(--font-mono)', fontSize: 10, color: 'var(--text-dim)' }}>
            <span>{Number(level.xp).toLocaleString()} / {Number(level.xp_for_next).toLocaleString()} XP ({level.progress_pct}%)</span>
            <span>{level.next_rank ? <>NEXT RANK: <b style={{ color: 'var(--emerald)' }}>{level.next_rank}</b> <span style={{ color: 'var(--text-dim)' }}>(Lv {level.next_rank_level})</span></> : <b style={{ color: 'var(--gold)' }}>MAX RANK</b>}</span>
          </div>
        </div>

        <div className="panel">
          <div className="panel-title"><i className="fas fa-fire" style={{ color: 'var(--gold)' }}></i> MINING STREAK</div>
          {mining.next_streak_tier ? (
            <>
              <div className="upgrade-bar-track" style={{ height: 12 }}>
                <div className="upgrade-bar-fill" style={{ width: `${mining.streak_progress_pct}%`, background: 'linear-gradient(90deg, var(--gold), var(--magenta))' }}></div>
              </div>
              <div style={{ display: 'flex', justifyContent: 'space-between', marginTop: 8, fontFamily: 'var(--font-mono)', fontSize: 10, color: 'var(--text-dim)' }}>
                <span>{mining.streak}d streak ({mining.streak_progress_pct}%)</span>
                <span>NEXT TIER: <b style={{ color: 'var(--gold)' }}>{mining.next_streak_tier}d</b></span>
              </div>
            </>
          ) : (
            <div style={{ textAlign: 'center', padding: 20, color: 'var(--text-dim)', fontSize: 13 }}>
              <i className="fas fa-fire" style={{ fontSize: 24, display: 'block', marginBottom: 8, color: 'var(--gold)' }}></i>
              Max streak tier reached! <b style={{ color: 'var(--gold)' }}>{mining.streak}d</b>
            </div>
          )}
          <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 10, marginTop: 12 }}>
            <div style={{ background: 'var(--bg-input)', border: '1px solid var(--border-dim)', borderRadius: 8, padding: 10, textAlign: 'center' }}>
              <div style={{ fontFamily: 'var(--font-mono)', fontSize: 9, color: 'var(--text-dim)', letterSpacing: 1 }}>BLOCKS</div>
              <div style={{ fontFamily: 'var(--font-display)', fontSize: 16, fontWeight: 800, color: 'var(--cyan)' }}>{Number(mining.total_blocks || 0).toLocaleString()}</div>
            </div>
            <div style={{ background: 'var(--bg-input)', border: '1px solid var(--border-dim)', borderRadius: 8, padding: 10, textAlign: 'center' }}>
              <div style={{ fontFamily: 'var(--font-mono)', fontSize: 9, color: 'var(--text-dim)', letterSpacing: 1 }}>BEST STREAK</div>
              <div style={{ fontFamily: 'var(--font-display)', fontSize: 16, fontWeight: 800, color: 'var(--gold)' }}>{mining.max_streak || 0}d</div>
            </div>
          </div>
        </div>
      </div>

      {goals.length > 0 && (
        <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit,minmax(220px,1fr))', gap: 14, marginTop: 20 }}>
          {goals.map((g, i) => <GoalCard key={i} goal={g} />)}
        </div>
      )}

      <div className="grid-2" style={{ gap: 20, marginTop: 20 }}>
        <div className="panel">
          <div className="panel-title"><i className="fas fa-terminal" style={{ color: 'var(--magenta)' }}></i> MOST USED COMMANDS</div>
          {topCommands.length === 0 ? (
            <div style={{ textAlign: 'center', padding: 24, color: 'var(--text-dim)' }}>No command usage yet.</div>
          ) : (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
              {topCommands.map((c, i) => (
                <div key={i}>
                  <div style={{ display: 'flex', justifyContent: 'space-between', fontFamily: 'var(--font-mono)', fontSize: 11, marginBottom: 4 }}>
                    <span style={{ color: 'var(--text-secondary)' }}><b style={{ color: 'var(--cyan)' }}>{c.command}</b></span>
                    <span style={{ color: 'var(--text-dim)' }}>{c.count.toLocaleString()}</span>
                  </div>
                  <div className="upgrade-bar-track" style={{ height: 6 }}>
                    <div className="upgrade-bar-fill" style={{ width: `${(c.count / maxCmd) * 100}%`, background: 'var(--magenta)' }}></div>
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>

        <div className="panel">
          <div className="panel-title"><i className="fas fa-chart-pie" style={{ color: 'var(--emerald)' }}></i> ACTIVITY SNAPSHOT</div>
          <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 12 }}>
            {[
              { label: 'Transactions', value: Number(stats.total_transactions || 0).toLocaleString(), color: 'var(--cyan)' },
              { label: 'Tips Sent', value: Number(stats.total_tips || 0).toLocaleString(), color: 'var(--magenta)' },
              { label: 'Total Earned', value: Number(stats.total_earned || 0).toLocaleString(), color: 'var(--gold)' },
              { label: 'Account Age', value: stats.account_age_days != null ? `${stats.account_age_days}d` : '—', color: 'var(--emerald)' },
            ].map((s, i) => (
              <div key={i} style={{ background: 'var(--bg-input)', border: '1px solid var(--border-dim)', borderRadius: 8, padding: 14, textAlign: 'center' }}>
                <div style={{ fontFamily: 'var(--font-mono)', fontSize: 9, color: 'var(--text-dim)', letterSpacing: 1, marginBottom: 4 }}>{s.label}</div>
                <div style={{ fontFamily: 'var(--font-display)', fontSize: 16, fontWeight: 800, color: s.color }}>{s.value}</div>
              </div>
            ))}
          </div>
        </div>
      </div>
    </section>
  )
}

function Web3FastDepositPanel({ depositAddresses }) {
  const { wallet, sendFastDeposit, txStatus, error } = useWeb3Wallet()
  const [modalOpen, setModalOpen] = useState(false)
  const [token, setToken] = useState('ETH_ARB')
  const [amount, setAmount] = useState('0.01')

  const TOKEN_OPTIONS = [
    { id: 'ETH_ARB', name: 'ETH (Arbitrum One)', symbol: 'ETH', chain: 'arbitrum', type: 'metamask', icon: '🔵' },
    { id: 'ETH_OP', name: 'ETH (Optimism)', symbol: 'ETH', chain: 'optimism', type: 'metamask', icon: '🔴' },
    { id: 'AVAX', name: 'AVAX (Avalanche C-Chain)', symbol: 'AVAX', chain: 'avalanche', type: 'metamask', icon: '🔺' },
    { id: 'S', name: 'S (Sonic Mainnet)', symbol: 'S', chain: 'sonic', type: 'metamask', icon: '💨' },
    { id: 'MATIC', name: 'MATIC / POL (Polygon)', symbol: 'MATIC', chain: 'polygon', type: 'metamask', icon: '🟣' },
    { id: 'BNB', name: 'BNB (BNB Smart Chain)', symbol: 'BNB', chain: 'bnb', type: 'metamask', icon: '🟡' },
    { id: 'TRX', name: 'TRX (TRON Network)', symbol: 'TRX', chain: 'tron', type: 'tronlink', icon: '🔴' },
    { id: 'TON', name: 'TON (The Open Network)', symbol: 'TON', chain: 'ton', type: 'tonkeeper', icon: '💎' },
  ]

  const selectedOption = TOKEN_OPTIONS.find(o => o.id === token) || TOKEN_OPTIONS[0]

  const handleDeposit = async () => {
    if (!wallet) {
      setModalOpen(true)
      return
    }

    let targetAddress = depositAddresses?.evm_address
    if (selectedOption.chain === 'tron') targetAddress = depositAddresses?.tron_address || depositAddresses?.evm_address
    if (selectedOption.chain === 'ton') targetAddress = 'UQDTEMPEST_TON_HOT_WALLET'

    if (!targetAddress) {
      alert('Deposit address unavailable. Use /deposit in Discord or generate your wallet.')
      return
    }

    try {
      await sendFastDeposit({
        toAddress: targetAddress,
        amount,
        symbol: selectedOption.symbol
      })
    } catch (e) {
      console.error(e)
    }
  }

  return (
    <section style={{ marginTop: 24 }}>
      <div className="section-header">
        <div className="section-icon" style={{ background: '#ffa56515', color: 'var(--cyan)' }}>
          <i className="fas fa-bolt"></i>
        </div>
        <div className="section-title">Web3 deposit</div>
        <div className="section-desc">Sign with your connected wallet</div>
      </div>

      <div className="panel" style={{ border: '1px solid var(--line-accent)', background: 'linear-gradient(180deg, rgba(110, 231, 240, 0.04) 0%, rgba(18, 18, 21, 0.95) 100%)' }}>
        <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(min(240px, 100%), 1fr))', gap: 16, alignItems: 'center' }}>
          <div>
            <label style={{ fontFamily: 'var(--font-mono)', fontSize: 11, color: 'var(--text-dim)', letterSpacing: 1, display: 'block', marginBottom: 6 }}>
              SELECT NETWORK & TOKEN
            </label>
            <select
              value={token}
              onChange={e => setToken(e.target.value)}
              style={{
                width: '100%',
                background: 'var(--bg-input)',
                border: '1px solid var(--border-dim)',
                color: 'var(--text-primary)',
                padding: '10px 14px',
                borderRadius: 8,
                fontFamily: 'var(--font-body)',
                fontSize: 13,
                outline: 'none'
              }}
            >
              {TOKEN_OPTIONS.map(opt => (
                <option key={opt.id} value={opt.id}>
                  {opt.icon} {opt.name}
                </option>
              ))}
            </select>
          </div>

          <div>
            <label style={{ fontFamily: 'var(--font-mono)', fontSize: 11, color: 'var(--text-dim)', letterSpacing: 1, display: 'block', marginBottom: 6 }}>
              DEPOSIT AMOUNT
            </label>
            <input
              type="number"
              step="any"
              value={amount}
              onChange={e => setAmount(e.target.value)}
              placeholder="0.01"
              style={{
                width: '100%',
                background: 'var(--bg-input)',
                border: '1px solid var(--border-dim)',
                color: 'var(--cyan)',
                padding: '10px 14px',
                borderRadius: 8,
                fontFamily: 'var(--font-mono)',
                fontSize: 14,
                fontWeight: 700,
                outline: 'none'
              }}
            />
          </div>

          <div style={{ display: 'flex', flexDirection: 'column', justifyContent: 'flex-end', height: '100%' }}>
            <label style={{ fontFamily: 'var(--font-mono)', fontSize: 11, color: 'var(--text-dim)', letterSpacing: 1, display: 'block', marginBottom: 6 }}>
              WALLET STATUS
            </label>
            {wallet ? (
              <button
                className="btn-primary"
                onClick={handleDeposit}
                disabled={txStatus?.loading}
                style={{
                  padding: '10px 16px',
                  background: 'linear-gradient(90deg, var(--cyan), var(--emerald))',
                  color: '#040b14',
                  fontWeight: 800,
                  fontSize: 13,
                  border: 'none',
                  borderRadius: 8,
                  cursor: 'pointer',
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'center',
                  gap: 8
                }}
              >
                {txStatus?.loading ? (
                  <><i className="fas fa-circle-notch fa-spin"></i> Signing...</>
                ) : (
                  <><i className="fas fa-paper-plane"></i> Deposit {amount} {selectedOption.symbol}</>
                )}
              </button>
            ) : (
              <button
                className="btn-primary"
                onClick={() => setModalOpen(true)}
                style={{
                  padding: '10px 16px',
                  background: 'rgba(0, 212, 255, 0.15)',
                  border: '1px solid var(--cyan)',
                  color: 'var(--cyan)',
                  fontWeight: 700,
                  fontSize: 13,
                  borderRadius: 8,
                  cursor: 'pointer',
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'center',
                  gap: 8
                }}
              >
                <i className="fas fa-plug"></i> Connect Web3 Wallet
              </button>
            )}
          </div>
        </div>

        {txStatus && (
          <div style={{
            marginTop: 16,
            padding: 12,
            borderRadius: 8,
            background: txStatus.success ? 'rgba(0, 255, 136, 0.1)' : 'rgba(255, 51, 85, 0.1)',
            border: `1px solid ${txStatus.success ? 'var(--emerald)' : 'var(--red)'}`,
            fontFamily: 'var(--font-mono)',
            fontSize: 12,
            color: txStatus.success ? 'var(--emerald)' : '#ff99aa',
            display: 'flex',
            alignItems: 'center',
            gap: 10
          }}>
            <i className={txStatus.success ? 'fas fa-check-circle' : 'fas fa-info-circle'}></i>
            <span>{txStatus.message || txStatus.error}</span>
            {txStatus.txHash && (
              <code style={{ marginLeft: 'auto', fontSize: 10 }}>TX: {txStatus.txHash.slice(0, 10)}...</code>
            )}
          </div>
        )}
      </div>

      <WalletConnectModal isOpen={modalOpen} onClose={() => setModalOpen(false)} />
    </section>
  )
}

function PanelState({ result, label }) {
  if (result.error) return <p role="alert">Could not load {label}.{' '}
    <button type="button" className="btn-secondary" onClick={result.refetch}>Retry</button>
  </p>
  return result.loading ? <p role="status">Loading {label}…</p> : null
}

function DeferredPanel({ children }) {
  const node = useRef(null)
  const [visible, setVisible] = useState(false)
  useEffect(() => {
    if (visible) return
    if (!window.IntersectionObserver) {
      setVisible(true)
      return
    }
    const observer = new IntersectionObserver(entries => {
      if (entries.some(entry => entry.isIntersecting)) {
        observer.disconnect()
        setVisible(true)
      }
    }, { rootMargin: '120px' })
    observer.observe(node.current)
    return () => observer.disconnect()
  }, [visible])
  return <div ref={node} style={{ minHeight: visible ? undefined : 160 }}>{visible ? children : null}</div>
}

class ChartBoundary extends Component {
  state = { failed: false }
  static getDerivedStateFromError() { return { failed: true } }
  render() {
    return this.state.failed ? <p role="alert">Could not load the portfolio chart.{' '}
      <button type="button" className="btn-secondary" onClick={this.props.retry}>Retry</button>
    </p> : this.props.children
  }
}

function PortfolioGraph({ balances }) {
  const [attempt, setAttempt] = useState(0)
  const Chart = useMemo(() => lazy(() => import('../components/PortfolioChart')), [attempt])
  return <ChartBoundary key={attempt} retry={() => setAttempt(number => number + 1)}>
    <Suspense fallback={<p role="status">Loading portfolio chart…</p>}>
      <Chart balances={balances} tokenIcon={tokenIcon} />
    </Suspense>
  </ChartBoundary>
}

function PendingOperations({ result }) {
  if (result.data && !Array.isArray(result.data.operations)) {
    return <div className="panel" role="status">Pending operations unavailable. <button className="orbit-secondary" onClick={result.refetch}>Retry</button></div>
  }
  if (!result.error && result.data?.operations.length === 0) return <section className="orbit-clear" aria-label="Pending operations">No pending operations.</section>
  return <section className="panel" aria-label="Pending operations">
    <div className="panel-title">PENDING OPERATIONS</div>
    <PanelState result={result} label="pending operations" />
    {result.data?.operations.map(operation => <div className="server-setting-row" key={operation.reference}>
      <strong>{operation.kind.startsWith('withdraw') ? 'Withdrawal' : 'Deposit'} · {operation.amount} {operation.token}</strong>
      <p>{operation.network.toUpperCase()} · {operation.status} · {new Date(operation.created).toLocaleString()}</p>
      {operation.explorer_url && <a href={operation.explorer_url} target="_blank" rel="noopener noreferrer">View on explorer</a>}
      {operation.status === 'Needs review' && <p>In Discord, open <code>/ticket operation {operation.reference}</code>.</p>}
    </div>)}
  </section>
}

function DeferredMining() {
  const result = useApi('/api/user/dashboard?part=mining', { interval: 60000 })
  return <>
    <PanelState result={result} label="mining stats" />
    {result.data && <MiningPanel mining={result.data.mining || {}} upgradeDefs={result.data.upgrade_defs || {}} />}
  </>
}

function TransactionPanel() {
  const result = useApi('/api/user/dashboard?part=history', { interval: 60000 })
  const txs = result.data?.recent_transactions || []
  if (!result.data) return <div className="panel"><PanelState result={result} label="transactions" /></div>
  return (
        <div className="panel">
          <PanelState result={result} label="transactions" />
          {txs.length === 0 ? (
            <div style={{ textAlign: 'center', padding: 24, color: 'var(--text-dim)' }}>
              <i className="fas fa-exchange-alt" style={{ fontSize: 24, marginBottom: 8, display: 'block' }}></i>
              <p>No transactions found.</p>
            </div>
          ) : (
            <>
              {txs.map((tx, i) => <TxRow key={i} tx={tx} />)}
              <div style={{ marginTop: 8, textAlign: 'center' }}>
                <span style={{ fontFamily: 'var(--font-mono)', fontSize: 10, color: 'var(--text-dim)', letterSpacing: 1 }}>
                  SHOWING LAST {txs.length} TRANSACTIONS
                </span>
              </div>
            </>
          )}
        </div>
  )
}

export default function Dashboard() {
  const { authenticated, login, loading: authLoading } = useAuth()
  const summary = useApi(authenticated ? '/api/user/dashboard?part=summary' : null, { interval: 60000 })
  const pending = useApi(authenticated ? '/api/user/dashboard?part=pending' : null, { interval: 60000 })
  const D = summary.data

  if (authLoading) return <p role="status">Loading account…</p>
  if (!authenticated) {
    return (
      <SatelliteHero>
        <h1>Your workspace</h1>
        <p>Sign in with Discord to view balances, track mining rewards and review your transactions.</p>
        <button className="orbit-primary" onClick={login}>Sign in with Discord →</button>
      </SatelliteHero>
    )
  }

  if (!D) return <div className="account-workspace">
    <div className="panel"><PanelState result={summary} label="wallet balances" /></div>
    <PendingOperations result={pending} />
  </div>

  const wallet = D.wallet || {}
  const balances = D.balances || []
  const avatarUrl = D.user?.avatar_url

  return (
    <div className="flat-hover-page account-workspace">
      <div className="account-overview">
        <LunarEffects satellite />
        {avatarUrl && <img src={avatarUrl} alt="" style={{ width: 64, height: 64, borderRadius: 16, border: '1px solid var(--border-dim)' }} />}
        <div>
          <div style={{ fontFamily: 'var(--font-display)', fontSize: 20, fontWeight: 800, color: 'var(--text-primary)', letterSpacing: 1 }}>
        {String(D.user?.username ?? '')}
        {D.user?.discriminator && D.user.discriminator !== '0' && <span style={{ color: 'var(--text-dim)', fontSize: 14 }}>#{String(D.user.discriminator)}</span>}
          </div>
          <div style={{ display: 'flex', gap: 10, marginTop: 6, flexWrap: 'wrap' }}>
            <span className="rank-tag" style={{ color: rankColors[wallet.rank] || 'var(--text-secondary)', borderColor: rankColors[wallet.rank] || 'var(--border-dim)' }}>
              {String(wallet.rank || 'Novice')}
            </span>
            <span style={{ fontFamily: 'var(--font-mono)', fontSize: 11, color: 'var(--text-secondary)', padding: '2px 8px', background: 'var(--bg-input)', borderRadius: 4, border: '1px solid var(--border-dim)' }}>
              LV {wallet.level || 1}
            </span>
            <span style={{ fontFamily: 'var(--font-mono)', fontSize: 11, color: 'var(--text-secondary)', padding: '2px 8px', background: 'var(--bg-input)', borderRadius: 4, border: '1px solid var(--border-dim)' }}>
              {Number(wallet.xp || 0).toLocaleString()} XP
            </span>
            {wallet.nft_verified && (
              <span style={{ fontFamily: 'var(--font-mono)', fontSize: 11, color: 'var(--emerald)', padding: '2px 8px', background: '#8acaab12', borderRadius: 4, border: '1px solid #8acaab30' }}>
                NFT VERIFIED
              </span>
            )}
          </div>
        </div>
        <div className="account-portfolio">
          <div style={{ fontFamily: 'var(--font-mono)', fontSize: 10, color: 'var(--text-dim)', letterSpacing: 1, marginBottom: 4 }}>PORTFOLIO VALUE</div>
          <div className="account-balance">
            ${Number(D.total_usd || 0).toFixed(2)}
          </div>
        </div>
      </div>

      <PendingOperations result={pending} />

      <div id="wallet" className="grid-2 task-anchor" style={{ marginTop: 24 }}>
        <div className="panel">
          <div className="panel-title"><i className="fas fa-wallet"></i> Token balances</div>
          {summary.error && <PanelState result={summary} label="wallet balances" />}
          {balances.length === 0 ? (
            <div style={{ textAlign: 'center', padding: 24, color: 'var(--text-dim)' }}>
              <i className="fas fa-coins" style={{ fontSize: 24, marginBottom: 8, display: 'block' }}></i>
              <p>No tokens yet. Use <code className="inline-code">/mine</code> or <code className="inline-code">/faucet</code> to start earning!</p>
            </div>
          ) : (
            <>
              {balances.map((b, i) => <BalanceRow key={i} b={b} />)}
              <div style={{ marginTop: 12, paddingTop: 12, borderTop: '1px solid var(--border-dim)', display: 'flex', justifyContent: 'space-between' }}>
                <span style={{ fontFamily: 'var(--font-display)', fontSize: 12, fontWeight: 700, color: 'var(--text-secondary)', letterSpacing: 1 }}>TOTAL</span>
                <span style={{ fontFamily: 'var(--font-display)', fontSize: 14, fontWeight: 800, color: 'var(--emerald)' }}>${Number(D.total_usd || 0).toFixed(4)}</span>
              </div>
            </>
          )}
        </div>

        <div className="panel">
          <div className="panel-title"><i className="fas fa-chart-pie"></i> Portfolio distribution</div>
          {balances.filter(b => b.usd_value > 0).length === 0 ? (
            <div style={{ textAlign: 'center', padding: 40, color: 'var(--text-dim)' }}>
              <i className="fas fa-chart-pie" style={{ fontSize: 32, marginBottom: 12, display: 'block' }}></i>
              <p>No priced assets to display chart.</p>
            </div>
          ) : (
            <DeferredPanel><PortfolioGraph balances={balances} /></DeferredPanel>
          )}
        </div>
      </div>

      <ProgressPanel />
      <Web3FastDepositPanel depositAddresses={wallet.deposit_addresses} />

      <section style={{ marginTop: 24 }}>
        <div className="section-header">
          <div className="section-icon" style={{ background: '#e7bd8815', color: 'var(--gold)' }}><i className="fas fa-hammer"></i></div>
          <div className="section-title">MINING</div>
          <div className="section-desc">YOUR STATS</div>
        </div>
        <DeferredPanel><DeferredMining /></DeferredPanel>
      </section>

      <section id="activity" className="task-anchor" style={{ marginTop: 24 }}>
        <div className="section-header">
          <div className="section-icon"><i className="fas fa-exchange-alt"></i></div>
          <div className="section-title">TRANSACTIONS</div>
          <div className="section-desc">RECENT</div>
        </div>
        <DeferredPanel><TransactionPanel /></DeferredPanel>
      </section>

      {wallet.deposit_addresses && Object.keys(wallet.deposit_addresses).length > 0 && (
        <section style={{ marginTop: 24 }}>
          <div className="section-header">
            <div className="section-icon" style={{ background: '#8acaab12', color: 'var(--emerald)' }}><i className="fas fa-download"></i></div>
            <div className="section-title">DEPOSIT ADDRESSES</div>
            <div className="section-desc">YOUR PERSONAL</div>
          </div>
          <div className="panel">
            {Object.entries(wallet.deposit_addresses).map(([key, addr]) => {
              const labels = { wax_account: 'WAX Memo', evm_address: 'EVM Address', banano_account: 'Banano Address', tron_address: 'Tron Address' }
              const icons = { wax_account: 'fas fa-cube', evm_address: 'fab fa-ethereum', banano_account: 'fas fa-seedling', tron_address: 'fas fa-bolt' }
              return (
                <div key={key} style={{ display: 'flex', alignItems: 'center', gap: 12, padding: '12px 0', borderBottom: '1px solid var(--line)' }}>
                  <i className={icons[key] || 'fas fa-key'} style={{ color: 'var(--cyan)', width: 20, textAlign: 'center' }}></i>
                  <div>
                    <div style={{ fontFamily: 'var(--font-mono)', fontSize: 10, color: 'var(--text-dim)', letterSpacing: 1, marginBottom: 4 }}>{labels[key] || key}</div>
          <div style={{ fontFamily: 'var(--font-mono)', fontSize: 12, color: 'var(--text-primary)', wordBreak: 'break-all' }}>{String(addr)}</div>
        </div>
        <button onClick={() => navigator.clipboard?.writeText(String(addr))} className="btn-secondary" style={{ marginLeft: 'auto', padding: '4px 12px', fontSize: 11 }}>
                    <i className="fas fa-copy"></i>
                  </button>
                </div>
              )
            })}
          </div>
        </section>
      )}
    </div>
  )
}
