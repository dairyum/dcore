import React from 'react'
import ReactDOM from 'react-dom/client'
import { BrowserRouter, Routes, Route } from 'react-router-dom'
import { AuthProvider } from './hooks/AuthContext'
import { Web3WalletProvider } from './hooks/useWeb3Wallet'
import Layout from './components/Layout'
import Home from './pages/Home'
import Commands from './pages/Commands'
import Docs from './pages/Docs'
import Changelog from './pages/Changelog'
import Scammers from './pages/Scammers'
import Mining from './pages/Mining'
import Leaderboards from './pages/Leaderboards'
import Support from './pages/Support'
import Login from './pages/Login'
import Dashboard from './pages/Dashboard'
import Explore from './pages/Explore'
import Verify from './pages/Verify'
import EmbedBuilder from './pages/EmbedBuilder'
import ServerSettings from './pages/ServerSettings'
import NFTs from './pages/NFTs'
import Admin from './pages/Admin'
import Legal from './pages/Legal'
import Terms from './pages/Terms'
import Privacy from './pages/Privacy'
import NotFound from './pages/NotFound'
import './styles.css'
import './theme-v3.css'
import './theme-v4.css'

ReactDOM.createRoot(document.getElementById('root')).render(
  <React.StrictMode>
    <BrowserRouter>
      <AuthProvider>
        <Web3WalletProvider>
          <Routes>
            <Route element={<Layout />}>
              <Route path="/" element={<Home />} />
              <Route path="/commands" element={<Commands />} />
              <Route path="/docs" element={<Docs />} />
              <Route path="/changelog" element={<Changelog />} />
              <Route path="/scammers" element={<Scammers />} />
              <Route path="/mining" element={<Mining />} />
              <Route path="/leaderboards" element={<Leaderboards />} />
              <Route path="/support" element={<Support />} />
              <Route path="/login" element={<Login />} />
              <Route path="/dashboard" element={<Dashboard />} />
              <Route path="/embed-builder" element={<EmbedBuilder />} />
              <Route path="/server-settings" element={<ServerSettings />} />
              <Route path="/nfts" element={<NFTs />} />
              <Route path="/admin" element={<Admin />} />
              <Route path="/legal" element={<Legal />} />
              <Route path="/terms" element={<Terms />} />
              <Route path="/privacy" element={<Privacy />} />
              <Route path="/explore" element={<Explore />} />
              <Route path="/explore/tx/:txHash" element={<Explore />} />
              <Route path="/explore/block/:blockNumber" element={<Explore />} />
              <Route path="*" element={<NotFound />} />
            </Route>
            <Route path="/verify" element={<Verify />} />
            <Route path="/verify/:token" element={<Verify />} />
          </Routes>
        </Web3WalletProvider>
      </AuthProvider>
    </BrowserRouter>
  </React.StrictMode>
)
