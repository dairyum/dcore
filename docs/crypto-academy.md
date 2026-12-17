# Crypto Academy and phishing practice

The English Discord interface provides six sequential lessons and six fictional, interactive security scenarios. Progress is global per Discord user and course version, so it follows the learner between servers and survives bot restarts.

## Learning route

- `/academy` opens the route and unlocked module selector.
- `/academy lesson [module]` opens a lesson; omitting the number chooses the next unfinished module.
- `/academy quiz [module]` starts a three-question quiz. Every answer receives an explanation. Pass all three questions to complete a module and unlock the next one. Retakes are allowed.
- `/academy progress` shows completed modules, learning XP and rank. `/academy leaderboard` shows the ten highest Academy XP totals, with deterministic tie ordering.
- `/scamtest` opens the phishing laboratory. `/scamtest start [scenario]` starts a scenario, and `/scamtest progress` shows completion.

The modules cover blockchain basics, wallet recovery, deposit networks and memos, signatures and allowances, liquidity and price risk, and community/NFT safety. Training scenarios cover support impersonation, pay-first rewards, deceptive domains, harmful allowances, compromised announcements and a verified deposit route. The last scenario teaches that recognizing safer instructions still requires checking their details.

Each completed module awards **100 Academy XP** and each completed scenario awards **40 Academy XP**, once per learner per course version. Academy XP is separate from wallet balances and the bot's global leveling XP. The route totals 840 points, with Crypto Rookie, Chain Explorer, Threat Spotter and Academy Graduate ranks. Replaying an activity never duplicates XP or NFT rewards.

Buttons are scoped to the learner who opened the session. Slash command replies are private. Prefix command replies are visible in the channel, clearly marked and protected from other users answering. Sessions expire after 15 minutes. Attempts are stored in `academy_attempts`, progress in `academy_progress`, and completion records in `academy_certificates`. Expired attempt records are removed after roughly one day; completion and progress remain. Opening the Academy reconciles completed attempts after a temporary database failure.

## Graduation and the actual NFT

Finish **all six modules and all six scenarios** to unlock:

1. `/academy certificate`: a personalized DCORE completion card and stable certificate ID.
2. `/academy verify <certificate-id>`: an independent lookup of the original learner and course completion record.
3. `/academy claim`: one real WAX AtomicAssets NFT, when owner-funded certificate stock is available.

The PNG completion card is a rendered learning record; it is not itself an on-chain NFT. The NFT reward uses **pre-minted certificate assets**, verified on WAX when the owner funds stock. This feature does not create a collection, mint assets or spend RAM automatically. The bot holds the NFT in its existing custodial vault and assigns it to the graduate's `/nft list`. External delivery uses the existing `/nft withdraw <asset-id> <wax-account>` flow. A transfer of the collectible does not change who originally completed the course; it is not a non-transferable credential, professional accreditation or financial qualification.

### Owner setup

1. Create and mint your Academy certificate collection/template on WAX using your usual NFT tools. Keep certificate artwork and template descriptions consistent with DCORE course completion.
2. Copy the two optional settings from `academy.env.example` into the bot environment: `ACADEMY_NFT_COLLECTION` and `ACADEMY_NFT_TEMPLATE_ID`. Restart the bot after changing them.
3. Deposit certificate NFTs into **your own owner NFT wallet inside the bot** with `/nft deposit`. The existing NFT vault uses its configured WAX custody account (`tempestgame1` in the current code).
4. Run `/academy stock <asset-id>` for each certificate you want to donate. The command verifies the chain-indexed asset owner, collection and template, and requires that the deposited NFT belongs to the invoking bot owner and is unlocked. It then removes that NFT from the owner's personal balance and reserves it as stock for a graduate. Keep stocked assets in the bot's custody account; do not transfer them manually or start a withdrawal while donating them.
5. Graduates use `/academy claim`. With no available stock, the earned completion record remains valid and the user can retry after replenishment. Nothing is presented as a minted or delivered NFT until a concrete asset is assigned.

Owner stock funding is restricted to the Discord application owner or the project's explicitly configured owner ID. Server administrator permissions alone do not grant this access. No NFT is minted or transferred to an external wallet during development, startup or course completion.

NFT assignment uses an atomic asset update, a per-certificate claim lease and a unique sparse `academy_certificate` index on `user_nfts`. If the bot stops after assigning the NFT but before saving the completion receipt, the next claim finds the original allocation. Repeated claims—including after withdrawal or resale—do not issue a replacement asset.

## Activation and verification

Restart the bot and use the existing slash-command sync. The Academy adds two slash command roots, `/academy` and `/scamtest`; all operations are subcommands or buttons. NFT configuration is optional for lessons, quizzes, scenarios and completion cards. Configure and fund stock to enable real NFT awards. Updated dashboard command descriptions require the usual dashboard restart.

Tests exercise progression, wrong answers, replay protection, expiry, concurrent answers, crash recovery, NFT stock/claim rules, owner access and Discord view ownership. Local tests use offline fixtures; they do not mint NFTs, move funds or contact real learners.

## Content references

- [Ethereum: security and scam prevention](https://ethereum.org/security/) — wallet secrets, independent verification, signatures, allowances and common crypto scams.
- [CISA: recognizing and reporting phishing](https://www.cisa.gov/secure-our-world/recognize-and-report-phishing) — suspicious requests, urgency and reporting.
- [AtomicAssets contract](https://github.com/pinknetworkx/atomicassets-contract) and [API](https://github.com/atomicassets/atomicassets-api) — the existing WAX NFT standard and indexed asset verification.

All phishing examples are fictional and use reserved `.invalid` domains without clickable claim/login buttons. Training accepts only multiple-choice decisions; it has no field for recovery words, passwords or private keys, performs no wallet signatures and sends no simulated attack messages to other people.
