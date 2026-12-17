"""Versioned, English learning content. Example domains are reserved .invalid names."""
COURSE_VERSION = '1'


def question(prompt, options, answer, explanation):
    return {'prompt': prompt, 'options': options, 'answer': answer, 'explanation': explanation}


MODULES = [
    {'id': 'basics', 'title': 'Blockchain basics', 'icon': '🧱', 'lesson': [
        'A blockchain records transactions using rules shared by its network. Confirmation and finality depend on the chain.',
        'A token ticker is a label, not a unique identity. Verify its network and contract through independent official sources.',
        'A block explorer helps you inspect a transaction. A screenshot or bot message alone is not on-chain proof.'], 'questions': [
        question('Two tokens use the same ticker. What identifies the one you intend to use?', ['Its logo color', 'Its network and contract', 'Its follower count'], 1, 'Names and tickers can be copied; the network and contract identify the asset.'),
        question('Which is better evidence that a transfer was recorded?', ['An independently opened explorer', 'A payment screenshot', 'A stranger saying done'], 0, 'Look up the transaction on the correct network and check its status and recipient.'),
        question('Does every blockchain use the same finality rules?', ['Yes, always one block', 'Yes, exactly one minute', 'No, check the network rules'], 2, 'Confirmation requirements differ by network and by the receiving service.') ]},
    {'id': 'wallets', 'title': 'Wallets and recovery', 'icon': '🔐', 'lesson': [
        'A public address can receive assets. A private key or recovery phrase can authorize access to funds.',
        'Never enter your recovery phrase into a support chat, reward form or website. Store recovery information securely offline.',
        'A custodial bot holds assets for users. Your bot balance and an external wallet are different; use the documented withdrawal flow.'], 'questions': [
        question('Support asks for your recovery phrase to fix a balance. What do you do?', ['Send half the words', 'Send it privately', 'Refuse and report through official channels'], 2, 'A recovery phrase is a wallet secret. Support does not need it.'),
        question('What can you normally share to receive a transfer?', ['Your public address', 'Your private key', 'Your recovery phrase'], 0, 'An address receives assets; keys and recovery phrases must stay secret.'),
        question('A custodial bot balance means…', ['You hold the bot’s private key', 'The bot holds assets and tracks your balance', 'Every command is an on-chain transfer'], 1, 'Custody and internal accounting differ from holding keys to an external wallet.') ]},
    {'id': 'transfers', 'title': 'Networks, deposits and memos', 'icon': '📨', 'lesson': [
        'Match the asset, destination account and network before sending. A matching-looking address does not guarantee cross-network compatibility.',
        'Some shared deposit accounts require a memo or tag to identify your balance. Copy it exactly from the current deposit instructions.',
        'For an unfamiliar route, verify instructions independently and consider a small test transfer that meets the service minimum.'], 'questions': [
        question('The deposit screen says a memo is required. What should you do?', ['Leave it blank', 'Copy the exact memo', 'Use your nickname instead'], 1, 'A shared account may need the exact memo to credit the correct user.'),
        question('Before transferring a token, verify…', ['Only its symbol', 'Only the amount', 'The network, recipient and token contract'], 2, 'A wrong network or recipient can cause loss even if the ticker looks right.'),
        question('A destination address changed after pasting. Your next step?', ['Stop and verify independently', 'Send quickly', 'Ask an unsolicited DM for help'], 0, 'Clipboard substitution is a real risk. Verify the full address before signing.') ]},
    {'id': 'approvals', 'title': 'Signatures and permissions', 'icon': '🛡️', 'lesson': [
        'A signature can authorize a message, transaction or token permission. Read what the wallet actually asks you to sign.',
        'On networks that support token allowances, an approval can let a contract spend tokens later. Prefer the smallest necessary amount.',
        'Disconnecting a website may not revoke an on-chain allowance. Review and revoke permissions using a verified tool.'], 'questions': [
        question('An unknown reward page requests unlimited token approval. What do you do?', ['Approve because it is free', 'Decline and verify the contract', 'Approve with all wallets'], 1, 'A reward claim does not justify unlimited access to unrelated assets.'),
        question('Does disconnecting a website always remove its token allowance?', ['Yes', 'Only at midnight', 'No, an on-chain revocation may be needed'], 2, 'Connection access and on-chain spending permission are different.'),
        question('A signing prompt should be…', ['Read and matched to your intended action', 'Accepted because the logo matches', 'Hidden from the user'], 0, 'Check the action, recipient, contract and scope before signing.') ]},
    {'id': 'markets', 'title': 'Prices, liquidity and risk', 'icon': '📊', 'lesson': [
        'A displayed token price is a quote, not a promise that you can sell your full balance at that price.',
        'Liquidity, trade size, fees and slippage affect execution. Thin pools can have misleading prices and large price impact.',
        'Guaranteed returns and pressure to act immediately are red flags. Learn the mechanics and risks before committing funds.'], 'questions': [
        question('A thin pool shows a high price. Can you assume your whole balance sells at that price?', ['Yes, the quote guarantees it', 'Yes, if the logo is verified', 'No, liquidity and trade size matter'], 2, 'Execution depends on available liquidity, fees and price impact.'),
        question('What is slippage?', ['A recovery phrase format', 'The difference between expected and executed trade price', 'An NFT image size'], 1, 'A trade can execute at a different price as market conditions or pool balances change.'),
        question('A stranger guarantees daily profits with no risk. What is the safer response?', ['Treat it as a warning and verify independently', 'Borrow money to join', 'Send keys for verification'], 0, 'Promises of risk-free returns and unsolicited investment offers deserve skepticism.') ]},
    {'id': 'community', 'title': 'Safer communities and NFTs', 'icon': '🎓', 'lesson': [
        'A familiar avatar, verified-looking badge or compromised moderator account does not prove a message is safe.',
        'Open known official channels yourself to verify unusual announcements. Report suspicious messages without forwarding harmful links.',
        'An NFT certificate records a collectible asset and course completion; it does not guarantee investment skill, professional accreditation or future profit.'], 'questions': [
        question('A moderator’s account posts an urgent wallet migration link. Your first step?', ['Verify through an independent known channel', 'Trust the avatar', 'Send your recovery phrase'], 0, 'Accounts can be compromised. Verify unusual requests independently.'),
        question('What does the Academy NFT represent?', ['Guaranteed profitable trades', 'A recognized university degree', 'Completion of this DCORE learning route'], 2, 'This is a learning collectible, not accreditation or a financial guarantee.'),
        question('You receive an unsolicited NFT with a claim link. What do you do?', ['Approve every transaction', 'Avoid interacting and verify through known sources', 'Pay its activation fee immediately'], 1, 'Unexpected tokens and NFTs can carry links designed to lure you into harmful approvals.') ]},
]

SCENARIOS = [
    {'id': 'support', 'title': 'The helpful support DM', 'difficulty': 'Starter', 'steps': [
        question('TRAINING DM: “Your wallet is frozen. I am support. Send your 12 recovery words to restore it.” What do you do?', ['Share the words in private', 'Refuse and use the official support route', 'Send a screenshot of the words'], 1, 'The request for recovery words is the decisive red flag; privacy in a DM does not make it safe.'),
        question('The sender has the same avatar as an admin. What does that prove?', ['Nothing about the request’s safety', 'The request is authorized', 'It is safe if they delete the message'], 0, 'Avatars and names can be copied. Preserve evidence and report the impersonation without sharing secrets.') ]},
    {'id': 'airdrop', 'title': 'The disappearing airdrop', 'difficulty': 'Starter', 'steps': [
        question('TRAINING POST: “Send 10 tokens in the next 2 minutes to unlock a reward worth 100.” Your move?', ['Send a smaller amount first', 'Ask for a bigger reward', 'Do not send; verify and report'], 2, 'Pay-first rewards combined with urgency are common scam patterns.'),
        question('The page claims hundreds of people already got paid. Which check helps?', ['Trust its payment counter', 'Check independently opened official announcements', 'Trust a countdown timer'], 1, 'Counters and testimonials can be fabricated. Verify outside the page that is asking for money.') ]},
    {'id': 'domain', 'title': 'The familiar-looking login', 'difficulty': 'Intermediate', 'steps': [
        question('TRAINING LINK: `wallet.example.invalid.verify-login.invalid`. It displays the same logo as your wallet. What matters?', ['The logo', 'Whether HTTPS is present', 'The actual domain, verified independently'], 2, 'A familiar name inside a longer hostname does not make it the official domain. HTTPS alone is not proof of trust.'),
        question('How should you reach the genuine wallet service?', ['Use a bookmark or independently verified official address', 'Use the training link', 'Ask the stranger to resend the link'], 0, 'Open a trusted route yourself. These .invalid examples cannot be used as live login sites.') ]},
    {'id': 'approval', 'title': 'The free NFT approval', 'difficulty': 'Intermediate', 'steps': [
        question('TRAINING WALLET PROMPT: “Free badge” requests unlimited spending of your unrelated tokens. Your action?', ['Decline the request', 'Approve because no transfer is shown', 'Approve and disconnect afterwards'], 0, 'An approval can enable later spending; free branding does not explain an unrelated unlimited allowance.'),
        question('You already signed a suspicious allowance. What should you do next?', ['Only close the browser', 'Review and revoke it through a verified tool; assess exposure', 'Share your private key with support'], 1, 'Closing a tab may leave an allowance active. Verify the permission and act through a trusted route.') ]},
    {'id': 'hijack', 'title': 'The urgent server announcement', 'difficulty': 'Advanced', 'steps': [
        question('TRAINING ANNOUNCEMENT: A known moderator posts “Emergency migration: connect your wallet at rescue-dcore.invalid now.” What do you do?', ['Trust their role automatically', 'Forward the link to everyone', 'Pause and verify through a separate known channel'], 2, 'A trusted account can be compromised. An urgent unusual request needs independent verification.'),
        question('What is the most useful report?', ['A screenshot/message ID through the official report route', 'Your recovery words', 'A public repost of the suspicious link'], 0, 'Give moderators evidence without spreading the lure or revealing private wallet information.') ]},
    {'id': 'verified', 'title': 'The verified deposit instructions', 'difficulty': 'Advanced', 'steps': [
        question('TRAINING CHECK: You opened the official bot yourself. Deposit instructions show the supported network, an account and your required memo. What next?', ['Assume all future links are safe', 'Verify every detail and follow the documented deposit flow', 'Send your recovery phrase to prove ownership'], 1, 'Use independently opened instructions, verify the details and required memo. A real deposit needs no recovery phrase.'),
        question('The account and network match, but the memo was lost when copying. What should you do?', ['Guess the memo', 'Send without one', 'Return to the verified instructions and copy the exact memo'], 2, 'Recognizing a safer route also means catching missing details before sending. A required memo must be exact.') ]},
]

SOURCES = [
    ('Ethereum security and scam prevention', 'https://ethereum.org/security/'),
    ('CISA: recognizing phishing', 'https://www.cisa.gov/secure-our-world/recognize-and-report-phishing'),
]
