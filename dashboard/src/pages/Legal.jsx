import { SUPPORT_SERVER } from '../data/config'
import { LegalSection as Section, LEGAL_EFFECTIVE_DATE as EFFECTIVE_DATE } from '../components/LegalLayout'

export default function Legal() {
  return (
    <div className="flat-hover-page">
      <section style={{ textAlign: 'center', padding: '48px 20px 32px' }}>
        <h1 style={{
          fontFamily: 'var(--font-display)', fontSize: 'clamp(28px, 5vw, 42px)', fontWeight: 900,
          background: 'linear-gradient(90deg, var(--cyan), var(--magenta), var(--gold))',
          backgroundSize: '200% 100%', WebkitBackgroundClip: 'text', WebkitTextFillColor: 'transparent',
          letterSpacing: 3, marginBottom: 12,
        }}>TERMS &amp; PRIVACY</h1>
        <p style={{ fontFamily: 'var(--font-body)', fontSize: 16, color: 'var(--text-secondary)', maxWidth: 640, margin: '0 auto', lineHeight: 1.6 }}>
          Terms of Use and Privacy Policy for DCORE Bot (the "DTEMPEST Ecosystem"), covering Discord, Telegram, Twitch and this dashboard.
        </p>
        <p style={{ fontFamily: 'var(--font-mono)', fontSize: 11, letterSpacing: 1, color: 'var(--text-dim)', marginTop: 14 }}>
          Effective date: {EFFECTIVE_DATE}
        </p>
      </section>

      <div className="panel" style={{ borderColor: 'var(--gold)', background: 'rgba(255,193,7,0.06)' }}>
        <div style={{ fontSize: 13, color: 'var(--text-secondary)', lineHeight: 1.7 }}>
          <i className="fas fa-triangle-exclamation" style={{ color: 'var(--gold)', marginRight: 8 }}></i>
          This is a general-purpose template, not legal advice. Because the Service custodies real cryptocurrency on
          users' behalf, you should have it reviewed by a qualified lawyer in your jurisdiction before relying on it.
        </div>
      </div>

      <div className="panel" style={{ display: 'flex', flexWrap: 'wrap', gap: 8 }}>
        <a href="/terms" className="btn-secondary" style={{ fontSize: 12, padding: '6px 14px' }}>Terms of Use</a>
        <a href="/privacy" className="btn-secondary" style={{ fontSize: 12, padding: '6px 14px' }}>Privacy Policy</a>
      </div>

      {/* ============================== TERMS OF USE ============================== */}
      <section style={{ marginTop: 8 }}>
        <div className="section-header">
          <div className="section-icon"><i className="fas fa-file-contract"></i></div>
          <div className="section-title" id="terms">TERMS OF USE</div>
          <div className="section-desc">DCORE / DTEMPEST</div>
        </div>

        <div className="panel">
          <Section id="terms-acceptance" title="1. ACCEPTANCE OF TERMS">
            <p>
              By using DCORE Bot on Discord, Telegram or Twitch, or by accessing this dashboard (together, the
              "Service"), you agree to these Terms of Use ("Terms"). If you do not agree, do not use the Service.
              We may update these Terms at any time; continued use after a change means you accept the revised Terms.
            </p>
          </Section>

          <Section id="terms-description" title="2. DESCRIPTION OF SERVICE">
            <p>
              The Service is a multi-chain crypto wallet, tipping, mining and mini-game bot. It maintains an
              off-chain balance for each user in our database and periodically consolidates ("sweeps") on-chain
              deposits into wallets we control. Supported networks and tokens can be viewed in Discord via the
              bot's <code>/supported</code> command and may change without notice.
            </p>
          </Section>

          <Section id="terms-eligibility" title="3. ELIGIBILITY">
            <p>
              You must be at least 18 years old, or the age of majority in your jurisdiction, and legally permitted
              to use cryptocurrency-related services where you live, to use the Service. By using it, you represent
              that you meet these requirements and are not on any sanctions or restricted-persons list.
            </p>
          </Section>

          <Section id="terms-accounts" title="4. ACCOUNTS &amp; WALLET LINKING">
            <p>
              Your account is tied to your Discord, Telegram or Twitch identity. Linking accounts across platforms
              (e.g. <code style={{ background: 'var(--bg-input)', padding: '1px 5px', borderRadius: 4 }}>/link_telegram</code>) merges
              your balances into a single wallet. You are responsible for the security of the platform accounts you
              use to access the Service — we cannot recover funds lost because a linked account was compromised.
            </p>
          </Section>

          <Section id="terms-custody" title="5. DEPOSITS, WITHDRAWALS &amp; CUSTODIAL RISK">
            <p style={{ marginBottom: 10 }}>
              <strong style={{ color: 'var(--text-primary)' }}>The Service is custodial.</strong> When you deposit, you send
              real cryptocurrency to an address we generate and control; your in-bot balance is an internal database
              record, not a direct on-chain claim. This means:
            </p>
            <ul style={{ margin: 0, paddingLeft: 20, display: 'flex', flexDirection: 'column', gap: 6 }}>
              <li>Deposits sent on the wrong network, to the wrong address, or without a required memo/destination
                tag are usually unrecoverable.</li>
              <li>Deposit crediting and withdrawal processing depend on third-party blockchain infrastructure and
                are not instantaneous — confirmation times vary by network.</li>
              <li>Withdrawals are subject to available liquidity in our hot wallets and may be delayed, capped, or
                temporarily paused for security or maintenance reasons.</li>
              <li>You are solely responsible for verifying destination addresses and network selection before
                confirming any transaction. Blockchain transactions cannot be reversed.</li>
            </ul>
          </Section>

          <Section id="terms-fees" title="6. FEES">
            <p>
              We do not charge a platform fee on deposits or withdrawals at this time, but real blockchain network
              fees apply to on-chain transactions and may, at our discretion, be deducted from withdrawal amounts or
              absorbed by us. Fee handling can change; check the relevant command's confirmation screen for the
              current fee before confirming a withdrawal.
            </p>
          </Section>

          <Section id="terms-virtual" title="7. IN-BOT ECONOMY TOKENS">
            <p>
              Some supported symbols are third-party or community tokens with independent, often thin, markets.
              Prices shown are estimates from external price sources and may be inaccurate, delayed, or unavailable.
              Rewards earned through mining, airdrops, trivia drops or games have no guaranteed value and are
              distributed at our discretion from a shared reward pool that can run out.
            </p>
          </Section>

          <Section id="terms-prohibited" title="8. PROHIBITED CONDUCT">
            <p style={{ marginBottom: 10 }}>You agree not to:</p>
            <ul style={{ margin: 0, paddingLeft: 20, display: 'flex', flexDirection: 'column', gap: 6 }}>
              <li>Use the Service for money laundering, terrorist financing, fraud, or any other illegal activity.</li>
              <li>Exploit bugs, race conditions, or unintended behavior for financial gain rather than reporting them.</li>
              <li>Use automation, scripts, or multiple accounts to abuse faucets, mining, airdrops, or rewards.</li>
              <li>Attempt to gain unauthorized access to other users' balances or our infrastructure.</li>
            </ul>
            <p style={{ marginTop: 10 }}>
              We may suspend or terminate access, and reverse or withhold ill-gotten balances, for any violation.
            </p>
          </Section>

          <Section id="terms-availability" title="9. NO WARRANTY / SERVICE AVAILABILITY">
            <p>
              The Service is provided "as is" and "as available," without warranties of any kind, express or
              implied, including merchantability, fitness for a particular purpose, or non-infringement. We do not
              guarantee uninterrupted, error-free, or secure operation, and may modify, suspend, or discontinue any
              part of the Service at any time.
            </p>
          </Section>

          <Section id="terms-liability" title="10. LIMITATION OF LIABILITY">
            <p>
              To the maximum extent permitted by law, we and our operators are not liable for any indirect,
              incidental, special, consequential, or exemplary damages, or for loss of funds resulting from user
              error, third-party network issues, smart contract or exchange failures, security incidents beyond our
              reasonable control, or market volatility. Our total liability for any claim is limited to the value of
              the specific balance directly affected, where required by applicable law.
            </p>
          </Section>

          <Section id="terms-termination" title="11. TERMINATION">
            <p>
              You may stop using the Service at any time. We may suspend or terminate your access at our discretion,
              including for suspected violation of these Terms, suspected fraud, or legal/regulatory reasons.
              Where we terminate an account in good standing, we will make reasonable efforts to help you withdraw
              your remaining balance.
            </p>
          </Section>

          <Section id="terms-law" title="12. GOVERNING LAW">
            <p>
              These Terms are governed by the laws of the operator's jurisdiction, without regard to conflict-of-law
              principles, except where local consumer-protection law provides otherwise. <em>(Placeholder — insert
              your actual jurisdiction here.)</em>
            </p>
          </Section>

          <Section id="terms-contact" title="13. CONTACT">
            <p>
              Questions about these Terms? Reach us on our{' '}
              <a href={SUPPORT_SERVER} target="_blank" rel="noopener" style={{ color: 'var(--cyan)' }}>Discord support server</a>{' '}
              or via the <a href="/support" style={{ color: 'var(--cyan)' }}>Support</a> page.
            </p>
          </Section>
        </div>
      </section>

      {/* ============================== PRIVACY POLICY ============================== */}
      <section style={{ marginTop: 24 }}>
        <div className="section-header">
          <div className="section-icon"><i className="fas fa-user-shield"></i></div>
          <div className="section-title" id="privacy">PRIVACY POLICY</div>
          <div className="section-desc">DCORE / DTEMPEST</div>
        </div>

        <div className="panel">
          <Section id="privacy-collect" title="1. INFORMATION WE COLLECT">
            <p style={{ marginBottom: 10 }}>We collect and store:</p>
            <ul style={{ margin: 0, paddingLeft: 20, display: 'flex', flexDirection: 'column', gap: 6 }}>
              <li><strong style={{ color: 'var(--text-primary)' }}>Platform identity</strong> — your Discord, Telegram
                and/or Twitch user ID, username, and avatar, obtained via each platform's official login/OAuth flow
                or bot API. We never see or store your platform password.</li>
              <li><strong style={{ color: 'var(--text-primary)' }}>Wallet &amp; transaction data</strong> — your in-bot
                token balances, generated deposit addresses, linked withdrawal addresses, and transaction history.</li>
              <li><strong style={{ color: 'var(--text-primary)' }}>Usage data</strong> — commands used, mining/game
                activity, and standard web server logs (IP address, browser user-agent) when you use this dashboard.</li>
              <li><strong style={{ color: 'var(--text-primary)' }}>Browser storage</strong> — session tokens and light
                preferences stored locally in your browser for the dashboard to keep you signed in.</li>
            </ul>
          </Section>

          <Section id="privacy-use" title="2. HOW WE USE INFORMATION">
            <p>
              We use this information to operate your wallet and balance, process deposits/withdrawals, prevent
              fraud and abuse, provide support, and improve the Service. We do not sell your personal data.
            </p>
          </Section>

          <Section id="privacy-sharing" title="3. DATA SHARING &amp; THIRD PARTIES">
            <p>
              Blockchain deposit/withdrawal addresses and transaction hashes are, by nature, public on their
              respective blockchains and viewable via public explorers. We query third-party price and blockchain
              APIs (e.g. CoinGecko, GeckoTerminal, Alcor, and network-specific explorers) to fetch prices and
              transaction data — these requests do not include your platform identity. We may disclose information
              if required by law or to protect the security of the Service and its users.
            </p>
          </Section>

          <Section id="privacy-security" title="4. DATA STORAGE &amp; SECURITY">
            <p>
              Data is stored in a managed database with access restricted to the bot's operators. No system is
              perfectly secure, and we cannot guarantee absolute security of any information you provide.
            </p>
          </Section>

          <Section id="privacy-cookies" title="5. COOKIES &amp; LOCAL STORAGE">
            <p>
              This dashboard uses browser local/session storage (not third-party ad-tracking cookies) to keep you
              logged in and remember light UI preferences. Disabling storage in your browser may prevent login from
              working correctly.
            </p>
          </Section>

          <Section id="privacy-retention" title="6. DATA RETENTION">
            <p>
              We retain account and transaction data for as long as your account is active and as needed to comply
              with legal obligations, resolve disputes, and enforce these Terms. Blockchain transaction records
              persist permanently on their respective public ledgers regardless of any deletion request.
            </p>
          </Section>

          <Section id="privacy-rights" title="7. YOUR RIGHTS">
            <p>
              You may request a copy of the personal data we hold about you, or request deletion of your account
              data (where not required for legal/financial record-keeping), by contacting us through our{' '}
              <a href={SUPPORT_SERVER} target="_blank" rel="noopener" style={{ color: 'var(--cyan)' }}>Discord support server</a>.
              Depending on your location, you may have additional rights under laws such as the GDPR or CCPA.
            </p>
          </Section>

          <Section id="privacy-children" title="8. CHILDREN'S PRIVACY">
            <p>
              The Service is not directed to, and must not be used by, anyone under 18 years old. We do not
              knowingly collect data from children. If we learn a minor has used the Service, we will close the
              account and delete associated data where feasible.
            </p>
          </Section>

          <Section id="privacy-changes" title="9. CHANGES TO THIS POLICY">
            <p>
              We may update this Privacy Policy from time to time. Material changes will be reflected by updating
              the effective date at the top of this page. Continued use of the Service after a change constitutes
              acceptance of the updated policy.
            </p>
          </Section>

          <Section id="privacy-contact" title="10. CONTACT">
            <p>
              For privacy questions or data requests, reach us on our{' '}
              <a href={SUPPORT_SERVER} target="_blank" rel="noopener" style={{ color: 'var(--cyan)' }}>Discord support server</a>{' '}
              or via the <a href="/support" style={{ color: 'var(--cyan)' }}>Support</a> page.
            </p>
          </Section>
        </div>
      </section>
    </div>
  )
}
