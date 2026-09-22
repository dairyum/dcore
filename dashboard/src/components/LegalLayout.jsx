export const LEGAL_EFFECTIVE_DATE = 'August 31, 2026'

export function LegalSection({ id, title, children }) {
  return (
    <section id={id} style={{ marginBottom: 32, scrollMarginTop: 100 }}>
      <h3 style={{ fontFamily: 'var(--font-display)', fontSize: 15, fontWeight: 700, color: 'var(--cyan)', letterSpacing: 1, marginBottom: 10 }}>{title}</h3>
      <div style={{ fontSize: 14, color: 'var(--text-secondary)', lineHeight: 1.75 }}>{children}</div>
    </section>
  )
}

export function LegalHero({ title, subtitle }) {
  return (
    <section style={{ textAlign: 'center', padding: '48px 20px 32px' }}>
      <h1 style={{
        fontFamily: 'var(--font-display)', fontSize: 'clamp(28px, 5vw, 42px)', fontWeight: 900,
        background: 'linear-gradient(90deg, var(--cyan), var(--magenta), var(--gold))',
        backgroundSize: '200% 100%', WebkitBackgroundClip: 'text', WebkitTextFillColor: 'transparent',
        letterSpacing: 3, marginBottom: 12,
      }}>{title}</h1>
      <p style={{ fontFamily: 'var(--font-body)', fontSize: 16, color: 'var(--text-secondary)', maxWidth: 640, margin: '0 auto', lineHeight: 1.6 }}>
        {subtitle}
      </p>
      <p style={{ fontFamily: 'var(--font-mono)', fontSize: 11, letterSpacing: 1, color: 'var(--text-dim)', marginTop: 14 }}>
        Effective date: {LEGAL_EFFECTIVE_DATE}
      </p>
    </section>
  )
}

export function LegalDisclaimer() {
  return (
    <div className="panel" style={{ borderColor: 'var(--gold)', background: 'rgba(255,193,7,0.06)' }}>
      <div style={{ fontSize: 13, color: 'var(--text-secondary)', lineHeight: 1.7 }}>
        <i className="fas fa-triangle-exclamation" style={{ color: 'var(--gold)', marginRight: 8 }}></i>
        This is a general-purpose template, not legal advice. Because the Service custodies real cryptocurrency on
        users' behalf, you should have it reviewed by a qualified lawyer in your jurisdiction before relying on it.
      </div>
    </div>
  )
}

export function LegalNav({ active }) {
  return (
    <div className="panel" style={{ display: 'flex', flexWrap: 'wrap', gap: 8 }}>
      <a href="/terms" className="btn-secondary" style={{ fontSize: 12, padding: '6px 14px', opacity: active === 'terms' ? 1 : 0.7 }}>Terms of Use</a>
      <a href="/privacy" className="btn-secondary" style={{ fontSize: 12, padding: '6px 14px', opacity: active === 'privacy' ? 1 : 0.7 }}>Privacy Policy</a>
    </div>
  )
}
