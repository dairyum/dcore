import React from 'react'

export function MetaMaskIcon({ size = 34, className = '' }) {
  return (
    <svg width={size} height={size} viewBox="0 0 32 32" fill="none" xmlns="http://www.w3.org/2000/svg" className={className} style={{ display: 'block', flexShrink: 0 }}>
      <rect width="32" height="32" rx="8" fill="#1C1814" />
      <path d="M28 4L18.2 11.2L20 6.9L28 4Z" fill="#E2761B" stroke="#E2761B" strokeWidth="0.4" strokeLinejoin="round"/>
      <path d="M4 4L11.9 11.3L10.2 6.9L4 4Z" fill="#E2761B" stroke="#E2761B" strokeWidth="0.4" strokeLinejoin="round"/>
      <path d="M24.4 22L21.8 25.8L27.4 27.5L28.9 22.1L24.4 22Z" fill="#E2761B" stroke="#E2761B" strokeWidth="0.4" strokeLinejoin="round"/>
      <path d="M3.1 22.1L4.6 27.5L10.2 25.8L7.6 22L3.1 22.1Z" fill="#E2761B" stroke="#E2761B" strokeWidth="0.4" strokeLinejoin="round"/>
      <path d="M9.9 14.1L8.2 16.5L13.8 16.8L13.6 10.7L9.9 14.1Z" fill="#E2761B" stroke="#E2761B" strokeWidth="0.4" strokeLinejoin="round"/>
      <path d="M22.1 14.1L18.3 10.6L18.2 16.8L23.8 16.5L22.1 14.1Z" fill="#E2761B" stroke="#E2761B" strokeWidth="0.4" strokeLinejoin="round"/>
      <path d="M10.2 25.8L13.4 24.3L10.6 22.1L10.2 25.8Z" fill="#E2761B" stroke="#E2761B" strokeWidth="0.4" strokeLinejoin="round"/>
      <path d="M18.6 24.3L21.8 25.8L21.4 22.1L18.6 24.3Z" fill="#E2761B" stroke="#E2761B" strokeWidth="0.4" strokeLinejoin="round"/>
      <path d="M21.8 25.8L18.6 24.3L18.8 27L18.7 28.1L21.8 25.8Z" fill="#D7C1B3" stroke="#D7C1B3" strokeWidth="0.4" strokeLinejoin="round"/>
      <path d="M10.2 25.8L13.3 28.1L13.2 27L13.4 24.3L10.2 25.8Z" fill="#D7C1B3" stroke="#D7C1B3" strokeWidth="0.4" strokeLinejoin="round"/>
      <path d="M13.5 19.5L10.4 18.6L8.2 16.5L13.8 16.8L13.5 19.5Z" fill="#233447" stroke="#233447" strokeWidth="0.4" strokeLinejoin="round"/>
      <path d="M18.5 19.5L18.2 16.8L23.8 16.5L21.6 18.6L18.5 19.5Z" fill="#233447" stroke="#233447" strokeWidth="0.4" strokeLinejoin="round"/>
      <path d="M7.6 22L10.6 22.1L10.4 18.6L6.1 15.4L7.6 22Z" fill="#CD6116" stroke="#CD6116" strokeWidth="0.4" strokeLinejoin="round"/>
      <path d="M21.6 18.6L21.4 22.1L24.4 22L25.9 15.4L21.6 18.6Z" fill="#CD6116" stroke="#CD6116" strokeWidth="0.4" strokeLinejoin="round"/>
      <path d="M23.8 16.5L18.2 16.8L18.5 19.5L21.6 18.6L25.9 15.4L28 4L18.2 11.2L22.1 14.1L23.8 16.5Z" fill="#F6851B" stroke="#F6851B" strokeWidth="0.4" strokeLinejoin="round"/>
      <path d="M4 4L6.1 15.4L10.4 18.6L13.5 19.5L13.8 16.8L8.2 16.5L9.9 14.1L13.6 10.7L4 4Z" fill="#F6851B" stroke="#F6851B" strokeWidth="0.4" strokeLinejoin="round"/>
      <path d="M18.5 19.5L13.5 19.5L13.4 24.3L18.6 24.3L18.5 19.5Z" fill="#C0AD9E" stroke="#C0AD9E" strokeWidth="0.4" strokeLinejoin="round"/>
      <path d="M18.7 28.1L18.8 27L16.4 25.3L13.2 27L13.3 28.1L15.7 29.5L18.7 28.1Z" fill="#161616" stroke="#161616" strokeWidth="0.4" strokeLinejoin="round"/>
    </svg>
  )
}

export function PhantomIcon({ size = 34, className = '' }) {
  return (
    <svg width={size} height={size} viewBox="0 0 32 32" fill="none" xmlns="http://www.w3.org/2000/svg" className={className} style={{ display: 'block', flexShrink: 0 }}>
      <rect width="32" height="32" rx="8" fill="url(#phantom-card-bg)" />
      <path d="M24 16C24 11.6 20.4 8 16 8C11.6 8 8 11.6 8 16C8 21.2 11.3 24 15.2 24C18.8 24 20.3 21.9 21.9 21.9C23.1 21.9 24 22.7 24 22.7C24 22.7 24 19.7 24 16Z" fill="url(#phantom-ghost-grad)" />
      <circle cx="13.2" cy="15.5" r="1.4" fill="#4B3FA8" />
      <circle cx="18.8" cy="15.5" r="1.4" fill="#4B3FA8" />
      <defs>
        <linearGradient id="phantom-card-bg" x1="0" y1="0" x2="32" y2="32" gradientUnits="userSpaceOnUse">
          <stop stopColor="#4E44CE" />
          <stop offset="1" stopColor="#2E2677" />
        </linearGradient>
        <linearGradient id="phantom-ghost-grad" x1="8" y1="8" x2="24" y2="24" gradientUnits="userSpaceOnUse">
          <stop stopColor="#FFFFFF" />
          <stop offset="1" stopColor="#E2DEFF" />
        </linearGradient>
      </defs>
    </svg>
  )
}

export function TronLinkIcon({ size = 34, className = '' }) {
  return (
    <svg width={size} height={size} viewBox="0 0 32 32" fill="none" xmlns="http://www.w3.org/2000/svg" className={className} style={{ display: 'block', flexShrink: 0 }}>
      <rect width="32" height="32" rx="8" fill="url(#tron-card-bg)" />
      {/* Glowing TRON 3D Crystal */}
      <path d="M5.5 7L26.5 10.6L21.8 27.5L5.5 7Z" fill="#C70008" />
      <path d="M26.5 10.6L15.8 14.6L21.8 27.5L26.5 10.6Z" fill="#FF1A23" />
      <path d="M5.5 7L15.8 14.6L21.8 27.5L5.5 7Z" fill="#E00007" />
      <path d="M5.5 7L15.8 14.6L26.5 10.6L5.5 7Z" fill="#FF535A" />
      <path d="M15.8 14.6L21.8 27.5L13.5 18.2L15.8 14.6Z" fill="#990005" opacity="0.6" />
      <defs>
        <linearGradient id="tron-card-bg" x1="0" y1="0" x2="32" y2="32" gradientUnits="userSpaceOnUse">
          <stop stopColor="#2B0D12" />
          <stop offset="1" stopColor="#140407" />
        </linearGradient>
      </defs>
    </svg>
  )
}

export function TonkeeperIcon({ size = 34, className = '' }) {
  return (
    <svg width={size} height={size} viewBox="0 0 32 32" fill="none" xmlns="http://www.w3.org/2000/svg" className={className} style={{ display: 'block', flexShrink: 0 }}>
      <rect width="32" height="32" rx="8" fill="url(#ton-card-bg)" />
      {/* Faceted TON Diamond */}
      <path d="M16 5.5L26.5 12.3L16 27.5L5.5 12.3L16 5.5Z" fill="url(#ton-base-grad)" />
      <path d="M16 5.5L5.5 12.3L16 15.2L26.5 12.3L16 5.5Z" fill="url(#ton-top-grad)" />
      <path d="M16 15.2L5.5 12.3L16 27.5V15.2Z" fill="#007AB8" />
      <path d="M16 15.2L26.5 12.3L16 27.5V15.2Z" fill="#0098EA" />
      <path d="M16 5.5V15.2L26.5 12.3L16 5.5Z" fill="#3DB9F5" />
      <path d="M16 5.5V15.2L5.5 12.3L16 5.5Z" fill="#1C98D8" />
      <defs>
        <linearGradient id="ton-card-bg" x1="0" y1="0" x2="32" y2="32" gradientUnits="userSpaceOnUse">
          <stop stopColor="#0B2138" />
          <stop offset="1" stopColor="#05101C" />
        </linearGradient>
        <linearGradient id="ton-top-grad" x1="5.5" y1="5.5" x2="26.5" y2="15.2" gradientUnits="userSpaceOnUse">
          <stop stopColor="#5CD3FF" />
          <stop offset="1" stopColor="#24A1DE" />
        </linearGradient>
        <linearGradient id="ton-base-grad" x1="5.5" y1="5.5" x2="26.5" y2="27.5" gradientUnits="userSpaceOnUse">
          <stop stopColor="#0098EA" />
          <stop offset="1" stopColor="#005A8C" />
        </linearGradient>
      </defs>
    </svg>
  )
}

export function WalletIconRenderer({ type, size = 32, className = '' }) {
  const t = (type || '').toLowerCase()
  if (t === 'metamask' || t === 'evm') return <MetaMaskIcon size={size} className={className} />
  if (t === 'phantom' || t === 'solana') return <PhantomIcon size={size} className={className} />
  if (t === 'tronlink' || t === 'tron') return <TronLinkIcon size={size} className={className} />
  if (t === 'tonkeeper' || t === 'ton') return <TonkeeperIcon size={size} className={className} />
  return <div style={{ width: size, height: size, borderRadius: 8, background: 'rgba(0, 212, 255, 0.1)', display: 'flex', alignItems: 'center', justifyContent: 'center', color: 'var(--cyan)' }}><i className="fas fa-wallet"></i></div>
}
