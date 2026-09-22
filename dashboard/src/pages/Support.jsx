import { DISCORD_INVITE, SUPPORT_SERVER, TOPGG_URL } from '../data/config'

const supportChannels = [
  { icon: 'fab fa-discord', title: 'Discord Server', desc: 'Join our community for live support, bug reports and feature requests.', link: SUPPORT_SERVER, label: 'Join Server', color: 'var(--cyan)' },
  { icon: 'fas fa-ticket', title: 'Support Tickets', desc: 'Use /ticket create in any server with DCORE to open a private support channel.', link: null, label: '/ticket create', color: 'var(--magenta)' },
  { icon: 'fas fa-arrow-up', title: 'Top.gg Page', desc: 'View the bot page, leave a review and vote for token rewards.', link: TOPGG_URL, label: 'View on Top.gg', color: 'var(--gold)' },
]

const faqs = [
  { q: 'How do I register my wallet?', a: 'Use /register in any server with DCORE. You will receive a personal deposit address and memo.' },
  { q: 'How long do deposits take?', a: 'WAX deposits are detected every ~60 seconds. TRON/TON/Lightning/EVM take from a few seconds to 1-2 minutes depending on network confirmations.' },
  { q: 'How does mining work?', a: 'Use /mine in Discord or Telegram to earn token rewards. Build streaks for XP multipliers and buy upgrades to boost your earnings.' },
  { q: 'I sent tokens to the wrong network!', a: 'Unfortunately cross-chain deposits to wrong networks are usually unrecoverable. Always double-check the network before sending.' },
  { q: 'How do I withdraw?', a: 'Use /withdraw [token] [amount] [address]. Make sure the address matches the token network.' },
  { q: 'What are the mining ranks?', a: 'Novice (Lv1+), Miner (Lv5+), Veteran (Lv10+), Elite (Lv20+), Legend (Lv30+). Level up by mining and earning XP.' },
]

export default function Support() {
  return (
    <>
      <div className="page-hero">
        <h1 className="page-title">SUPPORT</h1>
        <p className="page-subtitle">
          Get help with DCORE Bot (DTEMPEST Ecosystem). Open a ticket, join our community, or browse the FAQ below.
        </p>
      </div>

      <div className="stats-row" style={{ gridTemplateColumns: 'repeat(auto-fit,minmax(200px,1fr))' }}>
        {supportChannels.map((ch, i) => (
          <div className="panel" key={i} style={{ textAlign: 'center', padding: 28 }}>
            <div style={{ fontSize: 28, color: ch.color, marginBottom: 12 }}><i className={ch.icon}></i></div>
            <div style={{ fontFamily: 'var(--font-display)', fontSize: 14, fontWeight: 700, color: 'var(--text-primary)', letterSpacing: 1, marginBottom: 8 }}>{ch.title}</div>
            <div style={{ fontSize: 13, color: 'var(--text-secondary)', lineHeight: 1.6, marginBottom: 16 }}>{ch.desc}</div>
            {ch.link
              ? <a href={ch.link} target="_blank" rel="noopener" className="btn-secondary" style={{ fontSize: 13, padding: '8px 18px' }}><i className={ch.icon}></i> {ch.label}</a>
              : <span style={{ fontFamily: 'var(--font-mono)', fontSize: 12, padding: '6px 14px', background: 'var(--bg-input)', border: '1px solid var(--border-dim)', borderRadius: 6, color: ch.color }}>{ch.label}</span>
            }
          </div>
        ))}
      </div>

      <section style={{ marginTop: 32 }}>
        <div className="section-header">
          <div className="section-icon"><i className="fas fa-question-circle"></i></div>
          <div className="section-title">FAQ</div>
          <div className="section-desc">COMMON QUESTIONS</div>
        </div>
        <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
          {faqs.map((f, i) => (
            <div className="panel" key={i} style={{ marginBottom: 0 }}>
              <div style={{ fontFamily: 'var(--font-display)', fontSize: 14, fontWeight: 700, color: 'var(--cyan)', letterSpacing: 1, marginBottom: 8 }}>{f.q}</div>
              <div style={{ fontSize: 14, color: 'var(--text-secondary)', lineHeight: 1.6 }}>{f.a}</div>
            </div>
          ))}
        </div>
      </section>

      <section style={{ textAlign: 'center', padding: '40px 20px', marginTop: 32 }}>
        <h2 style={{ fontFamily: 'var(--font-display)', fontSize: 24, fontWeight: 800, background: 'linear-gradient(90deg, var(--cyan), var(--magenta))', WebkitBackgroundClip: 'text', WebkitTextFillColor: 'transparent', letterSpacing: 2, marginBottom: 16 }}>STILL NEED HELP?</h2>
        <p style={{ color: 'var(--text-secondary)', fontSize: 16, marginBottom: 28, maxWidth: 500, margin: '0 auto 28px' }}>Join our Discord community for real-time support from the team and other users.</p>
        <div className="hero-actions">
          <a href={SUPPORT_SERVER} target="_blank" rel="noopener" className="btn-primary"><i className="fab fa-discord"></i> Join Support Server</a>
          <a href={DISCORD_INVITE} target="_blank" rel="noopener" className="btn-secondary"><i className="fab fa-discord"></i> Add Bot to Server</a>
        </div>
      </section>
    </>
  )
}
