import { useState, useEffect, useCallback, createContext, useContext } from 'react'

const Web3WalletContext = createContext(null)

export const EVM_CHAINS = {
  '1': { name: 'Ethereum', symbol: 'ETH', rpc: 'https://eth.llamarpc.com' },
  '137': { name: 'Polygon', symbol: 'MATIC', rpc: 'https://polygon-rpc.com' },
  '56': { name: 'BNB Chain', symbol: 'BNB', rpc: 'https://bsc-dataseed.binance.org' },
  '42161': { name: 'Arbitrum One', symbol: 'ETH', rpc: 'https://arb1.arbitrum.io/rpc' },
  '10': { name: 'Optimism', symbol: 'ETH', rpc: 'https://mainnet.optimism.io' },
  '43114': { name: 'Avalanche C-Chain', symbol: 'AVAX', rpc: 'https://api.avax.network/ext/bc/C/rpc' },
  '146': { name: 'Sonic Mainnet', symbol: 'S', rpc: 'https://rpc.soniclabs.com' },
}

export function Web3WalletProvider({ children }) {
  const [wallet, setWallet] = useState(() => {
    const saved = localStorage.getItem('dtempest_web3_wallet')
    return saved ? JSON.parse(saved) : null
  })
  const [isConnecting, setIsConnecting] = useState(false)
  const [error, setError] = useState(null)
  const [txStatus, setTxStatus] = useState(null)

  useEffect(() => {
    if (wallet) {
      localStorage.setItem('dtempest_web3_wallet', JSON.stringify(wallet))
    } else {
      localStorage.removeItem('dtempest_web3_wallet')
    }
  }, [wallet])

  // ==================== 🦊 METAMASK / EVM ====================
  const connectMetaMask = useCallback(async () => {
    setIsConnecting(true)
    setError(null)
    try {
      if (typeof window.ethereum === 'undefined') {
        throw new Error('MetaMask is not installed. Please install it from metamask.io')
      }
      const accounts = await window.ethereum.request({ method: 'eth_requestAccounts' })
      const chainIdHex = await window.ethereum.request({ method: 'eth_chainId' })
      const chainId = parseInt(chainIdHex, 16).toString()
      const address = accounts[0]

      setWallet({
        type: 'metamask',
        name: 'MetaMask',
        icon: '🦊',
        address,
        chainId,
        chainName: EVM_CHAINS[chainId]?.name || `EVM Chain ${chainId}`,
        nativeSymbol: EVM_CHAINS[chainId]?.symbol || 'ETH'
      })
      return address
    } catch (err) {
      setError(err.message || 'Error connecting with MetaMask')
      throw err
    } finally {
      setIsConnecting(false)
    }
  }, [])

  // ==================== 👻 PHANTOM (SOLANA) ====================
  const connectPhantom = useCallback(async () => {
    setIsConnecting(true)
    setError(null)
    try {
      if (typeof window.solana === 'undefined' || !window.solana.isPhantom) {
        throw new Error('Phantom is not installed. Please install it from phantom.app')
      }
      const resp = await window.solana.connect()
      const address = resp.publicKey.toString()

      setWallet({
        type: 'phantom',
        name: 'Phantom',
        icon: '👻',
        address,
        chainName: 'Solana Mainnet',
        nativeSymbol: 'SOL'
      })
      return address
    } catch (err) {
      setError(err.message || 'Error connecting with Phantom')
      throw err
    } finally {
      setIsConnecting(false)
    }
  }, [])

  // ==================== 🔴 TRONLINK (TRON) ====================
  const connectTronLink = useCallback(async () => {
    setIsConnecting(true)
    setError(null)
    try {
      if (typeof window.tronWeb === 'undefined') {
        throw new Error('TronLink is not installed. Please install it from tronlink.org')
      }
      if (window.tronLink && window.tronLink.request) {
        await window.tronLink.request({ method: 'tron_requestAccounts' })
      }
      const address = window.tronWeb.defaultAddress.base58
      if (!address) {
        throw new Error('Please unlock your TronLink wallet and select an account')
      }

      setWallet({
        type: 'tronlink',
        name: 'TronLink',
        icon: '🔴',
        address,
        chainName: 'TRON Mainnet',
        nativeSymbol: 'TRX'
      })
      return address
    } catch (err) {
      setError(err.message || 'Error connecting with TronLink')
      throw err
    } finally {
      setIsConnecting(false)
    }
  }, [])

  // ==================== 💎 TONKEEPER / TON ====================
  const connectTon = useCallback(async () => {
    setIsConnecting(true)
    setError(null)
    try {
      if (typeof window.ton === 'undefined' && typeof window.tonkeeper === 'undefined') {
        throw new Error('TON Wallet (Tonkeeper/OpenMask) was not detected.')
      }
      const provider = window.ton || window.tonkeeper
      const accounts = await provider.send('ton_requestAccounts')
      const address = accounts[0]

      setWallet({
        type: 'tonkeeper',
        name: 'Tonkeeper',
        icon: '💎',
        address,
        chainName: 'The Open Network',
        nativeSymbol: 'TON'
      })
      return address
    } catch (err) {
      setError(err.message || 'Error connecting with Tonkeeper')
      throw err
    } finally {
      setIsConnecting(false)
    }
  }, [])

  // ==================== DISCONNECT ====================
  const disconnect = useCallback(() => {
    setWallet(null)
    setError(null)
    setTxStatus(null)
  }, [])

  // ==================== ⚡ 1-CLICK SEND TRANSACTION ====================
  const sendFastDeposit = useCallback(async ({ toAddress, amount, memo, symbol }) => {
    if (!wallet) throw new Error('No Web3 wallet connected')
    setTxStatus({ loading: true, message: 'Preparing transaction...' })
    setError(null)

    try {
      // 1. EVM (MetaMask)
      if (wallet.type === 'metamask') {
        if (!window.ethereum) throw new Error('MetaMask is disconnected')
        const valueHex = '0x' + BigInt(Math.floor(parseFloat(amount) * 1e18)).toString(16)
        const params = [{
          from: wallet.address,
          to: toAddress,
          value: valueHex,
        }]
        setTxStatus({ loading: true, message: 'Confirm the transaction in your MetaMask...' })
        const txHash = await window.ethereum.request({
          method: 'eth_sendTransaction',
          params
        })
        setTxStatus({ loading: false, success: true, txHash, message: 'Deposit sent successfully!' })
        return txHash
      }

      // 2. TRON (TronLink)
      if (wallet.type === 'tronlink') {
        if (!window.tronWeb) throw new Error('TronLink is disconnected')
        setTxStatus({ loading: true, message: 'Confirm the transaction in TronLink...' })
        const amountSun = Math.floor(parseFloat(amount) * 1_000_000)
        const tx = await window.tronWeb.trx.sendTransaction(toAddress, amountSun)
        const txHash = tx.txid || tx.transaction?.txID
        setTxStatus({ loading: false, success: true, txHash, message: 'TRON Deposit sent successfully!' })
        return txHash
      }

      // 3. TON
      if (wallet.type === 'tonkeeper') {
        const provider = window.ton || window.tonkeeper
        const nanoAmount = Math.floor(parseFloat(amount) * 1e9).toString()
        setTxStatus({ loading: true, message: 'Confirm the transfer in Tonkeeper...' })
        const tx = await provider.send('ton_sendTransaction', [{
          to: toAddress,
          value: nanoAmount,
          data: memo || ''
        }])
        setTxStatus({ loading: false, success: true, txHash: tx, message: 'TON Deposit sent successfully!' })
        return tx
      }

      throw new Error(`Direct transfer not supported for ${wallet.type}`)
    } catch (err) {
      setTxStatus({ loading: false, success: false, error: err.message })
      setError(err.message)
      throw err
    }
  }, [wallet])

  return (
    <Web3WalletContext.Provider value={{
      wallet,
      isConnecting,
      error,
      txStatus,
      connectMetaMask,
      connectPhantom,
      connectTronLink,
      connectTon,
      disconnect,
      sendFastDeposit
    }}>
      {children}
    </Web3WalletContext.Provider>
  )
}

export function useWeb3Wallet() {
  const context = useContext(Web3WalletContext)
  if (!context) {
    throw new Error('useWeb3Wallet must be used within a Web3WalletProvider')
  }
  return context
}
