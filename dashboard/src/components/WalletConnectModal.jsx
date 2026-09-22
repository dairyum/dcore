import { useState, useRef, useEffect } from 'react'
import { createPortal } from 'react-dom'
import { useWeb3Wallet } from '../hooks/useWeb3Wallet'
import {
  MetaMaskIcon,
  PhantomIcon,
  TronLinkIcon,
  TonkeeperIcon,
  WalletIconRenderer
} from './WalletIcons'

export function WalletConnectModal({ isOpen, onClose }) {
  const {
    wallet,
    isConnecting,
    error,
    connectMetaMask,
    connectPhantom,
    connectTronLink,
    connectTon,
    disconnect
  } = useWeb3Wallet()

  const modalRef = useRef(null)

  useEffect(() => {
    const handleKey = e => { if (e.key === 'Escape') onClose() }
    if (isOpen) {
      document.addEventListener('keydown', handleKey)
      // Prevent background scrolling while modal is open
      document.body.style.overflow = 'hidden'
    }
    return () => {
      document.removeEventListener('keydown', handleKey)
      document.body.style.overflow = ''
    }
  }, [isOpen, onClose])

  if (!isOpen) return null

  const handleConnect = async (fn) => {
    try {
      await fn()
      onClose()
    } catch (e) {
      // error handled in context
    }
  }

  const modalContent = (
    <div className="web3-modal-overlay" onClick={onClose}>
      <div className="web3-modal-card" onClick={e => e.stopPropagation()} ref={modalRef}>
        <div className="web3-modal-header">
          <div className="web3-modal-title">
            <i className="fas fa-wallet" style={{ color: 'var(--cyan)', marginRight: 10 }}></i>
            {wallet ? 'Connected Web3 Wallet' : 'Connect Web3 Wallet'}
          </div>
          <button className="web3-modal-close" onClick={onClose} aria-label="Close modal">
            <i className="fas fa-times"></i>
          </button>
        </div>

        <div className="web3-modal-body">
          {error && (
            <div className="web3-error-banner">
              <i className="fas fa-exclamation-triangle"></i> {error}
            </div>
          )}

          {wallet ? (
            <div className="web3-connected-view">
              <div className="web3-connected-badge">
                <span className="web3-wallet-icon">
                  <WalletIconRenderer type={wallet.type} size={36} />
                </span>
                <div>
                  <div style={{ fontWeight: 700, fontSize: 16 }}>{wallet.name}</div>
                  <div style={{ color: 'var(--cyan)', fontFamily: 'var(--font-mono)', fontSize: 12 }}>
                    {wallet.chainName}
                  </div>
                </div>
              </div>

              <div className="web3-address-box">
                <span style={{ color: 'var(--text-dim)', fontSize: 11 }}>Connected Address:</span>
                <code style={{ fontSize: 13, color: 'var(--emerald)', display: 'block', marginTop: 4 }}>
                  {wallet.address}
                </code>
              </div>

              <button
                className="btn-web3-disconnect"
                onClick={() => { disconnect(); onClose() }}
              >
                <i className="fas fa-power-off"></i> Disconnect Wallet
              </button>
            </div>
          ) : (
            <div className="web3-wallet-grid">
              <button
                className="web3-wallet-option"
                onClick={() => handleConnect(connectMetaMask)}
                disabled={isConnecting}
              >
                <div className="web3-option-icon">
                  <MetaMaskIcon size={34} />
                </div>
                <div className="web3-option-info">
                  <div className="web3-option-title">MetaMask / EVM</div>
                  <div className="web3-option-desc">Arbitrum, Optimism, AVAX, Sonic, BSC, Polygon</div>
                </div>
                <i className="fas fa-chevron-right web3-option-arrow"></i>
              </button>

              <button
                className="web3-wallet-option"
                onClick={() => handleConnect(connectPhantom)}
                disabled={isConnecting}
              >
                <div className="web3-option-icon">
                  <PhantomIcon size={34} />
                </div>
                <div className="web3-option-info">
                  <div className="web3-option-title">Phantom Wallet</div>
                  <div className="web3-option-desc">Solana Mainnet (SOL & SPL Tokens)</div>
                </div>
                <i className="fas fa-chevron-right web3-option-arrow"></i>
              </button>

              <button
                className="web3-wallet-option"
                onClick={() => handleConnect(connectTronLink)}
                disabled={isConnecting}
              >
                <div className="web3-option-icon">
                  <TronLinkIcon size={34} />
                </div>
                <div className="web3-option-info">
                  <div className="web3-option-title">TronLink</div>
                  <div className="web3-option-desc">TRON Network (TRX & USDT TRC-20)</div>
                </div>
                <i className="fas fa-chevron-right web3-option-arrow"></i>
              </button>

              <button
                className="web3-wallet-option"
                onClick={() => handleConnect(connectTon)}
                disabled={isConnecting}
              >
                <div className="web3-option-icon">
                  <TonkeeperIcon size={34} />
                </div>
                <div className="web3-option-info">
                  <div className="web3-option-title">Tonkeeper / TON</div>
                  <div className="web3-option-desc">The Open Network (TON & Jettons)</div>
                </div>
                <i className="fas fa-chevron-right web3-option-arrow"></i>
              </button>
            </div>
          )}
        </div>

        <div className="web3-modal-footer">
          <span>🔒 DCORE Non-Custodial Secure Connection (DTEMPEST Ecosystem)</span>
        </div>
      </div>
    </div>
  )

  return typeof document !== 'undefined' ? createPortal(modalContent, document.body) : null
}

export function ConnectWalletButton() {
  const [isOpen, setIsOpen] = useState(false)
  const { wallet, isConnecting } = useWeb3Wallet()

  const shortAddr = (addr) => {
    if (!addr) return ''
    return `${addr.slice(0, 4)}...${addr.slice(-4)}`
  }

  return (
    <>
      <button
        className={`btn-connect-wallet ${wallet ? 'connected' : ''}`}
        onClick={() => setIsOpen(true)}
      >
        {isConnecting ? (
          <><i className="fas fa-circle-notch fa-spin"></i> Connecting...</>
        ) : wallet ? (
          <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
            <WalletIconRenderer type={wallet.type} size={18} />
            <span>{shortAddr(wallet.address)}</span>
          </span>
        ) : (
          <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
            <i className="fas fa-plug" style={{ color: 'var(--cyan)' }}></i>
            <span>Connect Web3</span>
          </span>
        )}
      </button>

      <WalletConnectModal isOpen={isOpen} onClose={() => setIsOpen(false)} />
    </>
  )
}
