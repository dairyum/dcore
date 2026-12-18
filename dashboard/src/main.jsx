import React, { lazy, Suspense } from 'react'
import ReactDOM from 'react-dom/client'
import { watchBuild } from './liveUpdate'
import { BrowserRouter, Routes, Route } from 'react-router-dom'
import { AuthProvider } from './hooks/AuthContext'
import { Web3WalletProvider } from './hooks/useWeb3Wallet'
import Layout from './components/Layout'
import Home from './pages/Home'
import Commands from './pages/Commands'
import Docs from './pages/Docs'
import Changelog from './pages/Changelog'
import Scammers from './pages/Scammers'
import Leaderboards from './pages/Leaderboards'
import Support from './pages/Support'
import Status from './pages/Status'
import StatusWidget from './pages/StatusWidget'
import Login from './pages/Login'
import Dashboard from './pages/Dashboard'
import Verify from './pages/Verify'
import EmbedBuilder from './pages/EmbedBuilder'
import ServerSettings from './pages/ServerSettings'
import NFTs from './pages/NFTs'
import NFTMarket from './pages/NFTMarket'
import CreatorProfile from './pages/CreatorProfile'
const Admin = lazy(() => import('./pages/Admin'))
import Legal from './pages/Legal'
import Terms from './pages/Terms'
import Privacy from './pages/Privacy'
import NotFound from './pages/NotFound'
import OBSOverlay from './pages/OBSOverlay'
import TelegramWallet from './pages/TelegramWallet'
import CinemaRoom from './pages/CinemaRoom'
import './styles.css'
import './theme-v3.css'
import './theme-v4.css'
import './workspace-nav.css'
import './orbit.css'

const Mining = lazy(() => import('./pages/Mining'))

watchBuild()

ReactDOM.createRoot(document.getElementById('root')).render(
  <React.StrictMode>
    <BrowserRouter>
      <AuthProvider>
        <Web3WalletProvider>
          <Routes>
            <Route path="/overlay/tips" element={<OBSOverlay />} />
            <Route path="/telegram" element={<TelegramWallet />} />
            <Route path="/cinema/:guildId" element={<CinemaRoom />} />
            <Route path="/status/widget" element={<StatusWidget />} />
            <Route element={<Layout />}>
              <Route path="/" element={<Home />} />
              <Route path="/commands" element={<Commands />} />
              <Route path="/docs" element={<Docs />} />
              <Route path="/changelog" element={<Changelog />} />
              <Route path="/scammers" element={<Scammers />} />
              <Route path="/mining" element={<Suspense fallback={<p role="status">Loading mining…</p>}><Mining /></Suspense>} />
              <Route path="/leaderboards" element={<Leaderboards />} />
              <Route path="/support" element={<Support />} />
              <Route path="/status" element={<Status />} />
              <Route path="/login" element={<Login />} />
              <Route path="/dashboard" element={<Dashboard />} />
              <Route path="/embed-builder" element={<EmbedBuilder />} />
              <Route path="/server-settings" element={<ServerSettings />} />
              <Route path="/nfts/market" element={<NFTMarket />} />
              <Route path="/nfts" element={<NFTs />} />
              <Route path="/creators/:creatorId" element={<CreatorProfile />} />
              <Route path="/admin" element={<Suspense fallback={<p role="status">Loading admin…</p>}><Admin /></Suspense>} />
              <Route path="/legal" element={<Legal />} />
              <Route path="/terms" element={<Terms />} />
              <Route path="/privacy" element={<Privacy />} />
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
