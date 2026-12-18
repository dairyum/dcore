import { Line, Bar, Doughnut } from 'react-chartjs-2'
import { Chart as ChartJS, CategoryScale, LinearScale, PointElement, LineElement, BarElement, ArcElement, Title, Tooltip, Legend, Filler } from 'chart.js'
import { STREAK_TIERS } from '../data/config'
import { useApiMining } from '../hooks/useApi'

ChartJS.register(CategoryScale, LinearScale, PointElement, LineElement, BarElement, ArcElement, Title, Tooltip, Legend, Filler)

const chartOpts = {
  responsive: true,
  maintainAspectRatio: false,
  plugins: {
    legend: {
      labels: {
        usePointStyle: true,
        padding: 16,
        color: '#a2a2ac',
        font: { family: "'JetBrains Mono', monospace", size: 10 }
      }
    },
    tooltip: {
      backgroundColor: '#121215ee',
      borderColor: 'rgba(255, 255, 255, 0.12)',
      borderWidth: 1,
      padding: 12,
      cornerRadius: 8,
      titleColor: '#f4f4f2',
      bodyColor: '#a2a2ac'
    }
  },
  scales: {
    x: {
      grid: { color: 'rgba(255, 255, 255, 0.04)' },
      ticks: { color: '#a2a2ac', font: { size: 9 }, maxRotation: 45 }
    },
    y: {
      grid: { color: 'rgba(255, 255, 255, 0.04)' },
      ticks: { color: '#a2a2ac', font: { size: 10 } },
      beginAtZero: true
    }
  }
}

export default function Mining() {
  const { data, loading, error, refetch } = useApiMining()
  const LEVEL_RANKS = data?.level_ranks || []
  const UPGRADE_DEFS = data?.upgrade_defs || {}
  const MS = data ? {
    totalBlocks: data.total_blocks,
    activeMiners: data.active_miners,
    totalMiners: data.total_miners,
    avgStreak: data.avg_streak,
    maxStreak: data.max_streak,
    rankCounts: data.rank_counts || {},
    upgradeCounts: data.upgrade_counts || {},
    minersDaily: data.miners_daily || [],
    mineUsageDaily: data.mine_usage_daily || [],
    topMiners: data.top_miners || [],
    configs: data.configs || [],
  } : null

  if (error && !MS) return <div className="panel" role="status">Mining data unavailable. <button className="orbit-secondary" onClick={refetch}>Retry</button></div>
  if (loading || !MS) return <div className="panel" style={{ textAlign: 'center', padding: 60, color: 'var(--text-dim)' }}>Loading mining data...</div>

  const rankColors = { Novice: '#6b82a6', Miner: '#ffa565', Veteran: '#8acaab', Elite: '#e7bd88', Legend: '#cf9d95' }
  const rankLabels = LEVEL_RANKS.map(r => r.name)
  const rankData = LEVEL_RANKS.map(r => MS.rankCounts[r.name] || 0)
  const rankBg = LEVEL_RANKS.map(r => rankColors[r.name])

  return (
    <>
      <section className="orbit-collection">
        <div><h1>Mining dashboard</h1><p>Track block production, miner activity and equipment upgrades.</p></div>
        <span className="orbit-tool" aria-hidden="true" style={{ backgroundPosition: '100% 0%' }}/>
      </section>
      <div className="stats-row" style={{ gridTemplateColumns: 'repeat(auto-fit,minmax(150px,1fr))' }}>
        {[
          { v: MS.totalBlocks, l: 'Total Blocks', c: 'gold', i: 'fas fa-cube' },
          { v: MS.activeMiners, l: 'Active Today', c: 'emerald', i: 'fas fa-hammer' },
          { v: MS.totalMiners, l: 'Total Miners', c: 'cyan', i: 'fas fa-users' },
          { v: MS.avgStreak, l: 'Avg Streak', c: 'magenta', i: 'fas fa-fire' },
          { v: MS.maxStreak, l: 'Max Streak', c: 'purple', i: 'fas fa-mountain' },
        ].map(s => (
          <div className={`stat-card ${s.c}`} key={s.l}>
            <div className="stat-icon"><i className={s.i}></i></div>
            <div className="stat-value">{Number(s.v || 0).toLocaleString()}</div>
            <div className="stat-label">{s.l}</div>
          </div>
        ))}
      </div>

      <div className="grid-2">
        <div className="panel">
          <div className="panel-title"><i className="fas fa-chart-line"></i> ACTIVE MINERS — 30 DAYS</div>
          <div style={{ height: 280 }}><Line data={{ labels: MS.minersDaily.map(d => String(d.date ?? '').slice(5)), datasets: [{ label: 'Active Miners', data: MS.minersDaily.map(d => Number(d.count || 0)), borderColor: '#8acaab', backgroundColor: '#8acaab15', fill: true, tension: 0.4, pointRadius: 3, pointBackgroundColor: '#8acaab', pointBorderColor: '#0a0a0b', pointBorderWidth: 2 }] }} options={chartOpts} /></div>
        </div>
        <div className="panel">
          <div className="panel-title"><i className="fas fa-hammer"></i> /MINE USAGE — 30 DAYS</div>
          <div style={{ height: 280 }}><Bar data={{ labels: MS.mineUsageDaily.map(d => String(d.date ?? '').slice(5)), datasets: [{ label: '/mine Calls', data: MS.mineUsageDaily.map(d => Number(d.count || 0)), backgroundColor: '#e7bd8830', borderColor: '#e7bd88', borderWidth: 1, borderRadius: 4 }] }} options={chartOpts} /></div>
        </div>
      </div>

      <div className="grid-2">
        <div className="panel">
          <div className="panel-title"><i className="fas fa-medal"></i> RANK DISTRIBUTION</div>
          <div style={{ height: 280 }}><Doughnut data={{ labels: rankLabels, datasets: [{ data: rankData, backgroundColor: rankBg, borderColor: '#0a0a0b', borderWidth: 2, hoverBorderColor: '#ffa565' }] }} options={{ responsive: true, maintainAspectRatio: false, cutout: '65%', plugins: { legend: { position: 'right', labels: { usePointStyle: true, padding: 12, color: '#a2a2ac', font: { family: "'JetBrains Mono', monospace", size: 10 } } }, tooltip: { backgroundColor: '#121215ee', borderColor: 'rgba(255, 255, 255, 0.12)', borderWidth: 1, padding: 12, cornerRadius: 8, titleColor: '#f4f4f2', bodyColor: '#a2a2ac' } } }} /></div>
        </div>
        <div className="panel">
          <div className="panel-title"><i className="fas fa-trophy"></i> TOP MINERS</div>
          <table className="ranking-table">
            <thead><tr><th>#</th><th>Miner</th><th>Blocks</th><th>Streak</th><th>Rank</th></tr></thead>
            <tbody>{MS.topMiners.slice(0, 15).map((m, i) => (
              <tr key={i}>
                <td>{i < 3 ? <span className={`rank-badge rank-${i + 1}`}>{i + 1}</span> : <span className="rank-badge rank-n">{i + 1}</span>}</td>
                <td className="user-id-cell">{String(m.user_id ?? '')}</td>
                <td style={{ fontFamily: 'var(--font-display)', fontWeight: 700, color: 'var(--gold)' }}>{Number(m.total_blocks || 0).toLocaleString()}</td>
                <td style={{ color: 'var(--orange)' }}>{Number(m.streak || 0)}d</td>
                <td><span className="rank-tag">{String(m.rank_name ?? '')}</span></td>
              </tr>
            ))}</tbody>
          </table>
        </div>
      </div>

      <section style={{ marginTop: 24 }}>
        <div className="section-header">
          <div className="section-icon" style={{ background: '#bfb0a415', color: 'var(--purple)' }}><i className="fas fa-arrow-up"></i></div>
          <div className="section-title">UPGRADE DISTRIBUTION</div>
          <div className="section-desc">ALL MINERS</div>
        </div>
        <div className="upgrade-grid">
          {Object.entries(UPGRADE_DEFS).map(([ukey, udef]) => (
            <div className="panel" style={{ marginBottom: 0 }} key={ukey}>
              <div className="panel-title">{udef.emoji} {udef.name} <span style={{ marginLeft: 'auto', fontFamily: 'var(--font-mono)', fontSize: 10, color: 'var(--text-dim)' }}>MAX {udef.max_level}</span></div>
              <div className="upgrade-bars">
                {Array.from({ length: udef.max_level + 1 }, (_, lvl) => {
                  const count = MS.upgradeCounts[ukey]?.[lvl] || 0
                  const pct = MS.totalMiners > 0 ? (count / MS.totalMiners * 100).toFixed(1) : 0
                  return (
                    <div className="upgrade-bar-row" key={lvl}>
                      <span className="upgrade-lvl">Lv{lvl}</span>
                      <div className="upgrade-bar-track"><div className="upgrade-bar-fill" style={{ width: `${pct}%` }}></div></div>
                      <span className="upgrade-count">{count}</span>
                    </div>
                  )
                })}
              </div>
            </div>
          ))}
        </div>
      </section>

      {MS.configs.length > 0 && (
        <section style={{ marginTop: 32 }}>
          <div className="section-header">
            <div className="section-icon"><i className="fas fa-cog"></i></div>
            <div className="section-title">SERVER MINING CONFIGS</div>
            <div className="section-desc">{MS.configs.length} SERVERS</div>
          </div>
          <div className="panel">
            <table className="ranking-table">
              <thead><tr><th>Server</th><th>Token</th><th>Min Reward</th><th>Max Reward</th></tr></thead>
              <tbody>{MS.configs.map((cfg, i) => (
                <tr key={i}>
                  <td className="user-id-cell">{String(cfg.guild_id || 'unknown').slice(-8)}</td>
                  <td style={{ fontFamily: 'var(--font-display)', fontWeight: 700, color: 'var(--cyan)' }}>{String(cfg.token_symbol ?? '')}</td>
                  <td style={{ color: 'var(--emerald)' }}>{String(cfg.min_reward ?? '')}</td>
                  <td style={{ color: 'var(--gold)' }}>{String(cfg.max_reward ?? '')}</td>
                </tr>
              ))}</tbody>
            </table>
          </div>
        </section>
      )}

      <section style={{ marginTop: 32 }}>
        <div className="section-header">
          <div className="section-icon" style={{ background: '#8acaab12', color: 'var(--emerald)' }}><i className="fas fa-fire"></i></div>
          <div className="section-title">STREAK TIERS</div>
          <div className="section-desc">XP BONUSES</div>
        </div>
        <div className="grid-3" style={{ gap: 16 }}>
          {STREAK_TIERS.map(t => (
            <div key={t.days} style={{ background: 'var(--bg-input)', border: '1px solid var(--border-dim)', borderRadius: 8, padding: 16, textAlign: 'center' }}>
              <div style={{ fontSize: 20, marginBottom: 4 }}>{t.emoji}</div>
              <div style={{ fontFamily: 'var(--font-display)', fontSize: 13, fontWeight: 700, color: t.color }}>{t.days} Days</div>
              <div style={{ fontFamily: 'var(--font-mono)', fontSize: 11, color: 'var(--text-dim)' }}>{t.bonus}</div>
            </div>
          ))}
        </div>
      </section>
    </>
  )
}
