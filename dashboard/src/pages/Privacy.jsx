import { SUPPORT_SERVER } from '../data/config'
import { LegalSection, LegalHero } from '../components/LegalLayout'

export default function Privacy() {
  return (
    <div className="flat-hover-page">
      <LegalHero
        title="PRIVACY POLICY"
        subtitle={'Privacy Policy for DCORE Bot (the "DTEMPEST Ecosystem"), covering Discord, Telegram, Twitch and this dashboard.'}
      />

      <section style={{ marginTop: 8 }}>
        <div className="section-header">
          <div className="section-icon"><i className="fas fa-user-shield"></i></div>
          <div className="section-title">PRIVACY POLICY</div>
          <div className="section-desc">DCORE / DTEMPEST</div>
        </div>

        <div className="panel">
          <LegalSection id="privacy-collect" title="1. INFORMATION WE COLLECT">
            <p style={{ marginBottom: 10 }}>We collect and store:</p>
            <ul style={{ margin: 0, paddingLeft: 20, display: 'flex', flexDirection: 'column', gap: 6 }}>
              <li><strong style={{ color: 'var(--text-primary)' }}>Platform identity</strong> — your Discord, Telegram
                and/or Twitch user ID, username, and avatar, obtained via each platform's official login/OAuth flow
                or bot API. We never see or store your platform password.</li>
              <li><strong style={{ color: 'var(--text-primary)' }}>Wallet &amp; transaction data</strong> — your in-bot
                token balances, generated deposit addresses, linked withdrawal addresses, and transaction history.</li>
              <li><strong style={{ color: 'var(--text-primary)' }}>Usage data</strong> — commands used, mining/game
                activity, and standard web server logs (IP address, browser user-agent) when you use this dashboard.</li>
              <li><strong style={{ color: 'var(--text-primary)' }}>Session cookie</strong> — an essential, first-party
                HttpOnly cookie that keeps you signed in after Discord OAuth. Your browser may also store light UI
                preferences locally.</li>
            </ul>
          </LegalSection>

          <LegalSection id="privacy-use" title="2. HOW WE USE INFORMATION">
            <p>
              We use this information to operate your wallet and balance, process deposits/withdrawals, prevent
              fraud and abuse, provide support, and improve the Service. We do not sell your personal data.
            </p>
          </LegalSection>

          <LegalSection id="privacy-sharing" title="3. DATA SHARING &amp; THIRD PARTIES">
            <p>
              Blockchain deposit/withdrawal addresses and transaction hashes are, by nature, public on their
              respective blockchains and viewable via public explorers. We query third-party price and blockchain
              APIs (e.g. CoinGecko, GeckoTerminal, Alcor, and network-specific explorers) to fetch prices and
              transaction data — these requests do not include your platform identity. We may disclose information
              if required by law or to protect the security of the Service and its users.
            </p>
          </LegalSection>

          <LegalSection id="privacy-security" title="4. DATA STORAGE &amp; SECURITY">
            <p>
              Data is stored in a managed database with access restricted to the bot's operators. No system is
              perfectly secure, and we cannot guarantee absolute security of any information you provide.
            </p>
          </LegalSection>

          <LegalSection id="privacy-cookies" title="5. COOKIES &amp; LOCAL STORAGE">
            <p>
              This dashboard sets one first-party, essential session cookie (HttpOnly, not readable by page scripts)
              to keep you logged in after Discord OAuth — we do not use third-party or ad-tracking cookies. The page
              may also use browser local storage to remember light UI preferences. Disabling cookies/storage in your
              browser may prevent login from working correctly.
            </p>
          </LegalSection>

          <LegalSection id="privacy-retention" title="6. DATA RETENTION">
            <p>
              We retain account and transaction data for as long as your account is active and as needed to comply
              with legal obligations, resolve disputes, and enforce these Terms. Blockchain transaction records
              persist permanently on their respective public ledgers regardless of any deletion request.
            </p>
          </LegalSection>

          <LegalSection id="privacy-rights" title="7. YOUR RIGHTS">
            <p>
              You may request a copy of the personal data we hold about you, or request deletion of your account
              data (where not required for legal/financial record-keeping), by contacting us through our{' '}
              <a href={SUPPORT_SERVER} target="_blank" rel="noopener" style={{ color: 'var(--cyan)' }}>Discord support server</a>.
              Depending on your location, you may have additional rights under laws such as the GDPR or CCPA.
            </p>
          </LegalSection>

          <LegalSection id="privacy-children" title="8. CHILDREN'S PRIVACY">
            <p>
              The Service is not directed to, and must not be used by, anyone under 18 years old. We do not
              knowingly collect data from children. If we learn a minor has used the Service, we will close the
              account and delete associated data where feasible.
            </p>
          </LegalSection>

          <LegalSection id="privacy-changes" title="9. CHANGES TO THIS POLICY">
            <p>
              We may update this Privacy Policy from time to time. Material changes will be reflected by updating
              the effective date at the top of this page. Continued use of the Service after a change constitutes
              acceptance of the updated policy.
            </p>
          </LegalSection>

          <LegalSection id="privacy-contact" title="10. CONTACT">
            <p>
              For privacy questions or data requests, reach us on our{' '}
              <a href={SUPPORT_SERVER} target="_blank" rel="noopener" style={{ color: 'var(--cyan)' }}>Discord support server</a>{' '}
              or via the <a href="/support" style={{ color: 'var(--cyan)' }}>Support</a> page.
            </p>
          </LegalSection>

          <LegalSection title="RELATED">
            <p>
              See also our <a href="/terms" style={{ color: 'var(--cyan)' }}>Terms of Use</a>.
            </p>
          </LegalSection>
        </div>
      </section>
    </div>
  )
}
