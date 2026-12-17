export const DISCORD_INVITE = "https://discord.com/oauth2/authorize?client_id=1131700243071783013&permissions=582339613158470&integration_type=0&scope=bot"
export const SUPPORT_SERVER = "https://discord.gg/novopangea"
export const PARENT_BRAND = "NOVODIGITAL"
export const TOPGG_URL = "https://top.gg/bot/1131700243071783013"
export const TELEGRAM_BOT_URL = "https://t.me/DCORE_bot"

export const NETWORKS = [
  { name: 'WAX Network', type: 'NATIVE BLOCKCHAIN', color: 'var(--cyan)', desc: 'Deposit tokens to your WAX account with a unique memo. Deposits are detected automatically every 60 seconds. Requires memo for proper crediting.' },
  { name: 'BNB Smart Chain', type: 'BEP-20 TOKENS', color: 'var(--magenta)', desc: 'BEP-20 tokens supported. Each user gets a personal deposit address. 12 confirmations required (~1 min). Never send from the wrong network.' },
  { name: 'Polygon Network', type: 'ERC-20 TOKENS', color: 'var(--gold)', desc: 'ERC-20 tokens on Polygon. Personal deposit address per user. 128 confirmations required (~2-5 min). Requires MATIC for gas on withdrawals.' },
  { name: 'Arbitrum One', type: 'ERC-20 / L2', color: '#28a0f0', desc: 'Leading Ethereum L2 with massive liquidity and low fees. Dedicated EVM deposit address. Confirmations in 1-2 min.' },
  { name: 'Optimism Mainnet', type: 'ERC-20 / OP', color: '#ff0420', desc: 'Superchain EVM L2. Fast finality and minimal transaction fees. Shared EVM deposit address.' },
  { name: 'Avalanche C-Chain', type: 'ARC-20 TOKENS', color: '#e84142', desc: 'High-speed EVM contract chain. Instant sub-second finality with low AVAX network gas.' },
  { name: 'Sonic Mainnet', type: 'NATIVE / ERC-20', color: '#ff5722', desc: 'Next-generation high throughput network with sub-second finality and near-zero fees in native S.' },
  { name: 'Bitcoin Lightning', type: 'INSTANT MICROPAYMENTS', color: '#f7931a', desc: 'Instant layer-2 Bitcoin payments. Dynamic BOLT11 invoices with QR codes. Near-zero network fees in SATS or BTC.' },
  { name: 'Ethereum', type: 'ERC-20 TOKENS', color: 'var(--emerald)', desc: 'Native ETH and ERC-20 tokens. Personal deposit address per user. 12 confirmations required (~3 min). High gas fees may apply.' },
  { name: 'Tron Network', type: 'TRC-20 TOKENS', color: '#ff0013', desc: 'Global standard for USDT stablecoin transfers. Dedicated TRON address (T...). Confirmations in ~1 min with low fees.' },
  { name: 'The Open Network', type: 'TON & JETTONS', color: '#0088cc', desc: 'Telegram native blockchain ecosystem. Deposit TON and Jettons with your unique memo. Instant sub-second finality.' },
  { name: 'Dogecoin Network', type: 'NATIVE MEMECOIN', color: '#c2a633', desc: 'The original tip currency and memecoin. Dedicated Dogecoin address (D...). Fast confirmations and very low transaction fees.' },
  { name: 'Banano Network', type: 'NATIVE BLOCKCHAIN', color: 'var(--purple)', desc: 'Feeless native transfers. Deposit via your Banano address. Instant confirmations with no gas requirements.' },
]

export const STREAK_TIERS = [
  { days: 3, emoji: '⚡', bonus: '1.05x XP', color: 'var(--emerald)' },
  { days: 7, emoji: '🔥', bonus: '1.10x XP', color: 'var(--orange)' },
  { days: 14, emoji: '🥉', bonus: '1.15x XP', color: '#cd7f32' },
  { days: 30, emoji: '🥈', bonus: '1.20x XP', color: '#c0c0c0' },
  { days: 60, emoji: '🥇', bonus: '1.35x XP', color: 'var(--gold)' },
  { days: 365, emoji: '💎', bonus: '2.00x XP', color: 'var(--cyan)' },
]
