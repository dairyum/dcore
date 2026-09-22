import { SUPPORT_SERVER } from '../data/config'
import { LegalSection, LegalHero } from '../components/LegalLayout'

export default function Terms() {
  return (
    <div className="flat-hover-page">
      <LegalHero
        title="TERMS OF USE"
        subtitle={'Terms of Use for DCORE Bot (the "DTEMPEST Ecosystem"), covering Discord, Telegram, Twitch and this dashboard.'}
      />

      <section style={{ marginTop: 8 }}>
        <div className="section-header">
          <div className="section-icon"><i className="fas fa-file-contract"></i></div>
          <div className="section-title">TERMS OF USE</div>
          <div className="section-desc">DCORE / DTEMPEST</div>
        </div>

        <div className="panel">
          <LegalSection id="terms-acceptance" title="1. ACCEPTANCE OF TERMS">
            <p>
              By using DCORE Bot on Discord, Telegram or Twitch, or by accessing this dashboard (together, the
              "Service"), you agree to these Terms of Use ("Terms"). If you do not agree, do not use the Service.
              We may update these Terms at any time; continued use after a change means you accept the revised Terms.
            </p>
          </LegalSection>

          <LegalSection id="terms-description" title="2. DESCRIPTION OF SERVICE">
            <p>
              The Service is a multi-chain crypto wallet, tipping, mining and mini-game bot. It maintains an
              off-chain balance for each user in our database and periodically consolidates ("sweeps") on-chain
              deposits into wallets we control. Supported networks and tokens can be viewed in Discord via the
              bot's <code>/supported</code> command and may change without notice.
            </p>
          </LegalSection>

          <LegalSection id="terms-eligibility" title="3. ELIGIBILITY">
            <p>
              You must be at least 18 years old, or the age of majority in your jurisdiction, and legally permitted
              to use cryptocurrency-related services where you live, to use the Service. By using it, you represent
              that you meet these requirements and are not on any sanctions or restricted-persons list.
            </p>
          </LegalSection>

          <LegalSection id="terms-accounts" title="4. ACCOUNTS &amp; WALLET LINKING">
            <p>
              Your account is tied to your Discord, Telegram or Twitch identity. Linking accounts across platforms
              (e.g. <code style={{ background: 'var(--bg-input)', padding: '1px 5px', borderRadius: 4 }}>/link_telegram</code>) merges
              your balances into a single wallet. You are responsible for the security of the platform accounts you
              use to access the Service — we cannot recover funds lost because a linked account was compromised.
            </p>
          </LegalSection>

          <LegalSection id="terms-custody" title="5. DEPOSITS, WITHDRAWALS &amp; CUSTODIAL RISK">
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
          </LegalSection>

          <LegalSection id="terms-fees" title="6. FEES">
            <p>
              We do not charge a platform fee on deposits or withdrawals at this time, but real blockchain network
              fees apply to on-chain transactions and may, at our discretion, be deducted from withdrawal amounts or
              absorbed by us. Fee handling can change; check the relevant command's confirmation screen for the
              current fee before confirming a withdrawal.
            </p>
          </LegalSection>

          <LegalSection id="terms-virtual" title="7. IN-BOT ECONOMY TOKENS">
            <p>
              Some supported symbols are third-party or community tokens with independent, often thin, markets.
              Prices shown are estimates from external price sources and may be inaccurate, delayed, or unavailable.
              Rewards earned through mining, airdrops, trivia drops or games have no guaranteed value and are
              distributed at our discretion from a shared reward pool that can run out.
            </p>
          </LegalSection>

          <LegalSection id="terms-prohibited" title="8. PROHIBITED CONDUCT">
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
          </LegalSection>

          <LegalSection id="terms-availability" title="9. NO WARRANTY / SERVICE AVAILABILITY">
            <p>
              The Service is provided "as is" and "as available," without warranties of any kind, express or
              implied, including merchantability, fitness for a particular purpose, or non-infringement. We do not
              guarantee uninterrupted, error-free, or secure operation, and may modify, suspend, or discontinue any
              part of the Service at any time.
            </p>
          </LegalSection>

          <LegalSection id="terms-liability" title="10. LIMITATION OF LIABILITY">
            <p>
              To the maximum extent permitted by law, we and our operators are not liable for any indirect,
              incidental, special, consequential, or exemplary damages, or for loss of funds resulting from user
              error, third-party network issues, smart contract or exchange failures, security incidents beyond our
              reasonable control, or market volatility. Our total liability for any claim is limited to the value of
              the specific balance directly affected, where required by applicable law.
            </p>
          </LegalSection>

          <LegalSection id="terms-termination" title="11. TERMINATION">
            <p>
              You may stop using the Service at any time. We may suspend or terminate your access at our discretion,
              including for suspected violation of these Terms, suspected fraud, or legal/regulatory reasons.
              Where we terminate an account in good standing, we will make reasonable efforts to help you withdraw
              your remaining balance.
            </p>
          </LegalSection>

          <LegalSection id="terms-law" title="12. GOVERNING LAW">
            <p>
              These Terms are governed by the laws of the operator's jurisdiction, without regard to conflict-of-law
              principles, except where local consumer-protection law provides otherwise. <em>(Placeholder — insert
              your actual jurisdiction here.)</em>
            </p>
          </LegalSection>

          <LegalSection id="terms-contact" title="13. CONTACT">
            <p>
              Questions about these Terms? Reach us on our{' '}
              <a href={SUPPORT_SERVER} target="_blank" rel="noopener" style={{ color: 'var(--cyan)' }}>Discord support server</a>{' '}
              or via the <a href="/support" style={{ color: 'var(--cyan)' }}>Support</a> page.
            </p>
          </LegalSection>

          <LegalSection title="RELATED">
            <p>
              See also our <a href="/privacy" style={{ color: 'var(--cyan)' }}>Privacy Policy</a>.
            </p>
          </LegalSection>
        </div>
      </section>
    </div>
  )
}
