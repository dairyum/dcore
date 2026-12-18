import { useState } from 'react'
import { useApiCommands } from '../hooks/useApi'

const POWERED_BY = [
  {
    icon: 'fas fa-image',
    color: 'var(--magenta)',
    title: 'Image Generation',
    commands: '/imagine, /imagine_models',
    text: (
      <>
        Every image `/imagine` generates is rendered by{' '}
        <a href="https://pollinations.ai" target="_blank" rel="noopener" style={{ color: 'var(--cyan)' }}>Pollinations.ai</a>.
        Free models (Flux, Z-Image, Kontext, ...) run at no cost per generation;
        a few premium models (Nanobanana, Seedream, GPT-Image, Klein) cost real
        money on Pollinations' end, so those are gated behind a small in-bot
        token cost and a cooldown — everything else in the bot's economy
        already costs something or has a cooldown, this just brings `/imagine`
        in line with that.
      </>
    ),
  },
  {
    icon: 'fas fa-comments',
    color: 'var(--cyan)',
    title: 'AI Chat',
    commands: '/chat, /ai',
    text: (
      <>
        Conversational replies come from{' '}
        <a href="https://opencode.ai/zen/go" target="_blank" rel="noopener" style={{ color: 'var(--cyan)' }}>OpenCode Go</a>{' '}
        (an OpenAI-compatible endpoint), running the DeepSeek V4 Flash model.
      </>
    ),
  },
  {
    icon: 'fas fa-brain',
    color: 'var(--gold)',
    title: 'Trivia Questions',
    commands: '/triviadrop',
    text: (
      <>
        Questions come from{' '}
        <a href="https://opentdb.com" target="_blank" rel="noopener" style={{ color: 'var(--cyan)' }}>Open Trivia DB</a>,
        a free public trivia API — not AI-generated, so answers are
        consistent and verifiable.
      </>
    ),
  },
  {
    icon: 'fas fa-coins',
    color: 'var(--emerald)',
    title: 'Prices & Charts',
    commands: '/price, /compare, /swap_quote',
    text: (
      <>
        WAX-native tokens price off <strong>Alcor Exchange</strong>; charts fall
        back to <strong>GeckoTerminal</strong>'s on-chain data when Alcor has no
        history for a pair. Everything else prices off <strong>CoinGecko</strong>.
      </>
    ),
  },
  {
    icon: 'fas fa-right-left',
    color: 'var(--purple)',
    title: 'Token Swaps',
    commands: '/swap, /swap_quote',
    text: <>Trades execute against real <strong>Alcor Exchange</strong> AMM liquidity pools on the WAX chain — not an internal order book.</>,
  },
  {
    icon: 'fas fa-cloud-sun',
    color: 'var(--cyan)',
    title: 'Weather',
    commands: '/weather',
    text: <>Forecasts come from <a href="https://open-meteo.com" target="_blank" rel="noopener" style={{ color: 'var(--cyan)' }}>Open-Meteo</a>, a free keyless weather API.</>,
  },
  {
    icon: 'fas fa-magnifying-glass',
    color: 'var(--gold)',
    title: 'Web Search',
    commands: '/search',
    text: <>Results come from Google Custom Search, with DuckDuckGo as a fallback, then summarized by AI.</>,
  },
  {
    icon: 'fas fa-images',
    color: 'var(--magenta)',
    title: 'NFTs',
    commands: '/nft ...',
    text: <>Every NFT command reads and writes the real WAX blockchain via the AtomicAssets protocol — deposits, withdrawals and marketplace sales are genuine on-chain (or, for marketplace trades between two bot users, off-chain ledger moves of assets the bot already custodies) transfers, not simulated.</>,
  },
]

export default function Docs() {
  const [activeCat, setActiveCat] = useState(null)
  const { data, loading } = useApiCommands()

  if (loading) return <div className="panel" style={{ textAlign: 'center', padding: 60, color: 'var(--text-dim)' }}>Loading documentation...</div>

  const sections = data?.sections || {}
  const catEntries = Object.entries(sections)

  return (
    <>
      <div className="page-hero">
        <h1 className="page-title">Documentation</h1>
        <p className="page-subtitle">
          What every command does, what it's for, and — for the ones backed by an
          external service — exactly what that service is.
        </p>
      </div>

      <section style={{ marginBottom: 36 }}>
        <div className="section-header">
          <div className="section-icon" style={{ background: '#e7bd8815', color: 'var(--gold)' }}><i className="fas fa-plug"></i></div>
          <div className="section-title">POWERED BY</div>
          <div className="section-desc">WHAT'S ACTUALLY RUNNING UNDER THE HOOD</div>
        </div>
        <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(280px, 1fr))', gap: 16 }}>
          {POWERED_BY.map(item => (
            <div className="panel" key={item.title} style={{ padding: 20 }}>
              <div style={{ display: 'flex', alignItems: 'center', gap: 10, marginBottom: 10 }}>
                <div style={{ width: 36, height: 36, borderRadius: 10, background: `${item.color}18`, display: 'flex', alignItems: 'center', justifyContent: 'center', flexShrink: 0 }}>
                  <i className={item.icon} style={{ color: item.color, fontSize: 15 }}></i>
                </div>
                <div>
                  <div style={{ fontFamily: 'var(--font-display)', fontSize: 14, fontWeight: 700, color: 'var(--text-primary)' }}>{item.title}</div>
                  <div style={{ fontFamily: 'var(--font-mono)', fontSize: 10, color: 'var(--text-dim)' }}>{item.commands}</div>
                </div>
              </div>
              <div style={{ fontSize: 13, color: 'var(--text-secondary)', lineHeight: 1.6 }}>{item.text}</div>
            </div>
          ))}
        </div>
      </section>

      <section>
        <div className="section-header">
          <div className="section-icon"><i className="fas fa-book"></i></div>
          <div className="section-title">COMMAND REFERENCE</div>
          <div className="section-desc">BY CATEGORY</div>
        </div>

        <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8, marginBottom: 28 }}>
          {catEntries.map(([key, cat]) => (
            <a
              key={key}
              href={`#docs-${key}`}
              onClick={() => setActiveCat(key)}
              className={activeCat === key ? 'btn-primary' : 'btn-secondary'}
              style={{ fontSize: 12, padding: '7px 14px', textDecoration: 'none' }}
            >
              <i className={`fas ${cat.icon || 'fa-terminal'}`}></i> {cat.name}
            </a>
          ))}
        </div>

        {catEntries.map(([key, cat]) => (
          <div key={key} id={`docs-${key}`} style={{ marginBottom: 40, scrollMarginTop: 90 }}>
            <div style={{ display: 'flex', alignItems: 'baseline', gap: 10, marginBottom: 4 }}>
              <span style={{ width: 32, textAlign: 'center' }}><i className={`fas ${cat.icon || 'fa-terminal'}`} style={{ fontSize: 20, color: 'var(--cyan)' }}></i></span>
              <h2 style={{ fontFamily: 'var(--font-display)', fontSize: 20, fontWeight: 800, color: 'var(--text-primary)', margin: 0 }}>{cat.name}</h2>
            </div>
            <p style={{ color: 'var(--text-secondary)', fontSize: 14, marginBottom: 16, marginLeft: 32 }}>{cat.description}</p>

            <div className="panel" style={{ padding: 0, overflow: 'hidden' }}>
              {Object.entries(cat.commands || {}).map(([name, info], i, arr) => (
                <div
                  key={name}
                  style={{
                    padding: '14px 20px',
                    borderBottom: i < arr.length - 1 ? '1px solid var(--border-dim)' : 'none',
                    display: 'grid',
                    gridTemplateColumns: 'minmax(160px, 220px) 1fr',
                    gap: 16,
                    alignItems: 'start',
                  }}
                >
                  <code style={{ fontFamily: 'var(--font-mono)', fontSize: 13, color: 'var(--cyan)', fontWeight: 700 }}>/{name}</code>
                  <div>
                    <div style={{ fontSize: 14, color: 'var(--text-primary)', marginBottom: 4 }}>{info.desc}</div>
                    <div style={{ fontFamily: 'var(--font-mono)', fontSize: 11, color: 'var(--text-dim)' }}>e.g. {info.example}</div>
                  </div>
                </div>
              ))}
            </div>
          </div>
        ))}
      </section>
    </>
  )
}
