import { DISCORD_INVITE, SUPPORT_SERVER, TOPGG_URL } from '../data/config'

const supportSteps = [
  { icon: 'fas fa-door-open', title: 'Join the Discord', desc: 'Enter the official DCORE community and use the support channels to reach the team.' },
  { icon: 'fas fa-receipt', title: 'Bring the details', desc: 'For wallet or transaction issues, include the token, network, amount and transaction hash.' },
  { icon: 'fas fa-ticket', title: 'Open a private ticket', desc: 'Use /ticket create in a server with DCORE when your request needs account-specific help.' },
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
      <div className="page-hero support-page-hero">
        <h1 className="page-title">SUPPORT</h1>
        <p className="page-subtitle">
          The official Discord is the fastest place to get help with DCORE, wallets, mining, and your community setup.
        </p>
      </div>

      <section className="support-discord-hub" aria-labelledby="discord-support-title">
        <div className="support-discord-mark" aria-hidden="true"><i className="fab fa-discord"></i></div>
        <div className="support-discord-copy">
          <p className="support-kicker">Official community</p>
          <h2 id="discord-support-title">Get support where DCORE lives.</h2>
          <p>Join the official Discord server for community help, bug reports, updates, and guidance from people who use DCORE every day.</p>
          <div className="support-discord-actions">
            <a href={SUPPORT_SERVER} target="_blank" rel="noopener" className="btn-primary">
              <i className="fab fa-discord"></i> Join the Discord server
            </a>
            <a href={DISCORD_INVITE} target="_blank" rel="noopener" className="btn-secondary">
              <i className="fas fa-plus"></i> Add DCORE to a server
            </a>
          </div>
        </div>
        <div className="support-discord-status">
          <i className="fas fa-circle"></i>
          Official support channel
        </div>
      </section>

      <section className="support-guide" aria-labelledby="support-guide-title">
        <div className="section-header">
          <div className="section-icon"><i className="fas fa-compass"></i></div>
          <div className="section-title" id="support-guide-title">HOW TO GET HELP</div>
          <div className="section-desc">A QUICKER PATH TO A USEFUL ANSWER</div>
        </div>
        <div className="support-steps">
          {supportSteps.map((step, index) => (
            <article className="support-step" key={step.title}>
              <span className="support-step-number">0{index + 1}</span>
              <i className={step.icon} aria-hidden="true"></i>
              <h3>{step.title}</h3>
              <p>{step.desc}</p>
            </article>
          ))}
        </div>
      </section>

      <section style={{ marginTop: 32 }}>
        <div className="section-header">
          <div className="section-icon"><i className="fas fa-question-circle"></i></div>
          <div className="section-title">FAQ</div>
          <div className="section-desc">COMMON QUESTIONS</div>
        </div>
        <div className="support-faq-list">
          {faqs.map((f, i) => (
            <details className="support-faq" key={i}>
              <summary>{f.q}<i className="fas fa-plus" aria-hidden="true"></i></summary>
              <p>{f.a}</p>
            </details>
          ))}
        </div>
      </section>

      <section className="support-vote-callout">
        <div>
          <h2>Want to support the project?</h2>
          <p>A vote or review on Top.gg helps more communities discover DCORE.</p>
        </div>
        <a href={TOPGG_URL} target="_blank" rel="noopener" className="btn-secondary"><i className="fas fa-arrow-up"></i> Visit DCORE on Top.gg</a>
      </section>
    </>
  )
}
