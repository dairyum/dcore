import { Doughnut } from 'react-chartjs-2'
import { Chart as ChartJS, ArcElement, Tooltip, Legend } from 'chart.js'

ChartJS.register(ArcElement, Tooltip, Legend)

export default function PortfolioChart({ balances, tokenIcon }) {
  const priced = balances.filter(b => b.usd_value > 0)
  const top = priced.slice(0, 8)
  if (top.length === 0) return null
  const othersVal = priced.slice(8).reduce((s, b) => s + Number(b.usd_value), 0)
  const bgColors = ['#ffa45f', '#98a9ba', '#e2c89a', '#79baab', '#bbaacb', '#af7553', '#cd8a8e', '#a1a7af']

  // Chart.js's built-in legend can only draw plain text on the canvas — for
  // custom Discord emoji tokens, b.emoji is a raw <:name:id> string, which
  // just renders as that literal text (no image). Building the legend as
  // real DOM below instead lets it show the same token icon images as the
  // Token Balances list (tokenIcon/img), not the emoji code.
  const legendItems = top.map((b, i) => ({
    icon: tokenIcon(b), emoji: String(b.emoji || ''), symbol: String(b.symbol ?? ''), color: bgColors[i],
  }))
  const data = top.map(b => b.usd_value)
  if (othersVal > 0) {
    data.push(othersVal)
    bgColors.push('#3d5278')
    legendItems.push({ icon: null, emoji: null, symbol: 'Others', color: '#3d5278' })
  }
  const labels = legendItems.map(l => l.symbol)

  return (
    <div className="orbit-distribution">
      <div style={{ flex: '0 1 190px', minWidth: 0, maxWidth: '100%', height: 190 }}>
        <Doughnut data={{
          labels,
          datasets: [{ data, backgroundColor: bgColors, borderColor: '#0a0a0b', borderWidth: 2, hoverBorderColor: '#ffdec2' }]
        }} options={{
          responsive: true, maintainAspectRatio: false, cutout: '65%',
          plugins: {
            legend: { display: false },
            // Canvas fillStyle/strokeStyle can't resolve CSS var() — Chart.js
            // renders these straight to the 2D context, not through the DOM,
            // so a var() string silently falls back to canvas's default black.
            // Same resolved values as theme-v4.css's --text/--text-2/--line-strong.
            tooltip: { backgroundColor: '#121215ee', borderColor: 'rgba(255, 255, 255, 0.13)', borderWidth: 1, padding: 10, cornerRadius: 8, titleColor: '#f4f4f2', bodyColor: '#a2a2ac',
              callbacks: { label: ctx => ` $${ctx.parsed.toFixed(4)}` }
            }
          }
        }} />
      </div>
      <div style={{ flex: 1, minWidth: 0, display: 'flex', flexDirection: 'column', gap: 9, maxHeight: 220, overflowY: 'auto' }}>
        {legendItems.map((l, i) => (
          <div key={i} style={{ display: 'flex', alignItems: 'center', gap: 8, fontFamily: 'var(--font-mono)', fontSize: 11, color: 'var(--text-2)' }}>
            <span style={{ width: 8, height: 8, borderRadius: '50%', background: l.color, flexShrink: 0 }} />
            {l.icon
              ? <img src={l.icon} alt={l.symbol} style={{ width: 15, height: 15, borderRadius: '50%', flexShrink: 0 }} loading="lazy" />
              : l.emoji ? <span style={{ flexShrink: 0, fontSize: 12 }}>{l.emoji}</span> : null}
            <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{l.symbol}</span>
          </div>
        ))}
      </div>
    </div>
  )
}

