import { useState, useEffect, useCallback } from 'react';
import { useAuth } from '../hooks/AuthContext';
import { useApi } from '../hooks/useApi';
import { useWebSocket } from '../hooks/useWebSocket';
import { Line } from 'react-chartjs-2';
import { Chart as ChartJS, CategoryScale, LinearScale, PointElement, LineElement, Title, Tooltip, Legend, Filler } from 'chart.js';

ChartJS.register(CategoryScale, LinearScale, PointElement, LineElement, Title, Tooltip, Legend, Filler);

const CHAINS = ['wax', 'bnb', 'polygon', 'ethereum', 'base'];
const CHAIN_INFO = {
  wax: { name: 'WAX', emoji: '🟣', color: '#5b2c6f', rpc: 'wax' },
  bnb: { name: 'BNB Chain', emoji: '🟡', color: '#f3ba2f', rpc: 'bsc' },
  polygon: { name: 'Polygon', emoji: '🟣', color: '#8247e5', rpc: 'polygon' },
  ethereum: { name: 'Ethereum', emoji: '🔵', color: '#627eea', rpc: 'ethereum' },
  base: { name: 'Base', emoji: '🔵', color: '#0052ff', rpc: 'base' },
};

const ORDER_SIDES = [
  { id: 'stop_loss', label: 'Stop-Loss', icon: 'fa-shield-halved' },
  { id: 'take_profit', label: 'Take-Profit', icon: 'fa-arrow-trend-up' },
  { id: 'limit_buy', label: 'Limit Buy', icon: 'fa-cart-plus' },
  { id: 'limit_sell', label: 'Limit Sell', icon: 'fa-cart-arrow-down' },
];

const BT_STRATEGIES = [
  { id: 'buy_hold', label: 'Buy & Hold', desc: 'Buy at start, hold until the end' },
  { id: 'dip_buy', label: 'Dip Buy', desc: 'Buy on a X% dip, sell on a Y% bounce' },
  { id: 'ma_cross', label: 'MA Cross', desc: 'Buy when fast MA crosses above slow MA' },
];

const chartOpts = {
  responsive: true, maintainAspectRatio: false,
  plugins: {
    legend: { display: false },
    tooltip: {
      backgroundColor: '#121215ee',
      borderColor: 'rgba(255, 255, 255, 0.12)',
      borderWidth: 1,
      padding: 12,
      cornerRadius: 8,
      titleColor: '#f4f4f2',
      bodyColor: '#a2a2ac'
    }
  },
  scales: {
    x: { grid: { color: 'rgba(255, 255, 255, 0.04)' }, ticks: { color: '#a2a2ac', font: { size: 9 } } },
    y: { grid: { color: 'rgba(255, 255, 255, 0.04)' }, ticks: { color: '#a2a2ac', font: { size: 10 } } }
  },
  interaction: { intersect: false, mode: 'index' }
};

function formatAmount(val, precision = 6) {
  if (val === null || val === undefined) return '0';
  const num = Number(val);
  if (num === 0) return '0';
  if (num < 0.000001) return num.toExponential(2);
  return num.toFixed(precision).replace(/\.?0+$/, '');
}

const fieldStyle = { width: '100%', padding: '10px 12px', background: 'var(--bg-input)', border: '1px solid var(--border-dim)', borderRadius: 8, color: 'var(--text-primary)', fontFamily: 'var(--font-mono)', fontSize: 13 };
const labelStyle = { fontFamily: 'var(--font-mono)', fontSize: 10, color: 'var(--text-dim)', display: 'block', marginBottom: 6, letterSpacing: 1 };

function Field({ label, children }) {
  return <div><label style={labelStyle}>{label}</label>{children}</div>;
}

const api = async (path, method = 'GET', body = null) => {
  const opts = { method, credentials: 'include', headers: {} };
  if (body) { opts.headers['Content-Type'] = 'application/json'; opts.body = JSON.stringify(body); }
  const res = await fetch(path, opts);
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);
  return data;
};

export default function Trading() {
  const { authenticated, loading: authLoading } = useAuth();
  const { data: tokensData, loading: tokensLoading } = useApi('/api/tokens');
  const { prices, connected } = useWebSocket();
  const [tab, setTab] = useState('swap');
  const [fromToken, setFromToken] = useState(null);
  const [toToken, setToToken] = useState(null);
  const [fromAmount, setFromAmount] = useState('');
  const [toAmount, setToAmount] = useState('');
  const [fromChain, setFromChain] = useState('wax');
  const [toChain, setToChain] = useState('wax');
  const [priceHistory, setPriceHistory] = useState({});
  const [quote, setQuote] = useState(null);
  const [slippage, setSlippage] = useState(0.5);
  const [swapLoading, setSwapLoading] = useState(false);
  const [swapMsg, setSwapMsg] = useState(null);

  // Orders
  const [orders, setOrders] = useState([]);
  const [orderForm, setOrderForm] = useState({ token: '', side: 'stop_loss', trigger_price: '', amount: '' });
  const [orderMsg, setOrderMsg] = useState(null);

  // Rewards
  const [rewards, setRewards] = useState(null);

  // Arbitrage
  const { data: arbData, loading: arbLoading, refetch: refetchArb } = useApi(authenticated ? '/api/trade/arbitrage' : null);

  // Backtest
  const [btForm, setBtForm] = useState({ symbol: '', strategy: 'buy_hold', dip_pct: 10, take_pct: 15, fast: 5, slow: 20 });
  const [btResult, setBtResult] = useState(null);
  const [btLoading, setBtLoading] = useState(false);

  const tokens = tokensData?.tokens || [];
  const fromTokens = tokens.filter(t => t.blockchain === fromChain);
  const toTokens = tokens.filter(t => t.blockchain === toChain);

  const loadOrders = useCallback(async () => {
    try { setOrders((await api('/api/trade/orders')).orders || []); } catch { /* ignore */ }
  }, []);

  const loadRewards = useCallback(async () => {
    try { setRewards(await api('/api/trade/rewards')); } catch { /* ignore */ }
  }, []);

  useEffect(() => {
    if (authenticated) { loadOrders(); loadRewards(); }
  }, [authenticated, loadOrders, loadRewards]);

  useEffect(() => {
    const fetchHistory = async () => {
      try { setPriceHistory(await api('/api/prices/history')); }
      catch (e) { console.error('Failed to fetch price history', e); }
    };
    fetchHistory();
    const interval = setInterval(fetchHistory, 60000);
    return () => clearInterval(interval);
  }, []);

  const handleFromAmountChange = (e) => {
    const val = e.target.value;
    setFromAmount(val);
    if (quote && fromToken && toToken && val) {
      const rate = quote.toAmount / quote.fromAmount;
      setToAmount((Number(val) * rate).toFixed(toToken.precision || 6));
    } else {
      setToAmount('');
    }
  };

  const handleFromTokenChange = (token) => { setFromToken(token); setFromAmount(''); setToAmount(''); setQuote(null); };
  const handleToTokenChange = (token) => { setToToken(token); setFromAmount(''); setToAmount(''); setQuote(null); };

  const fetchQuote = async () => {
    if (!fromToken || !toToken || !fromAmount) return;
    setSwapLoading(true);
    try {
      const data = await api('/api/trade/quote', 'POST', {
        from_token: fromToken.symbol, to_token: toToken.symbol, from_amount: fromAmount,
        from_chain: fromChain, to_chain: toChain, slippage: slippage / 100,
      });
      if (data.quote) { setQuote(data.quote); setToAmount(data.quote.toAmount.toFixed(toToken.precision || 6)); }
    } catch (e) { console.error('Quote failed', e); }
    finally { setSwapLoading(false); }
  };

  useEffect(() => {
    if (fromToken && toToken && fromAmount) {
      const timer = setTimeout(fetchQuote, 500);
      return () => clearTimeout(timer);
    }
  }, [fromToken, toToken, fromAmount, fromChain, toChain]);

  const handleSwap = async () => {
    if (!quote || swapLoading) return;
    setSwapLoading(true);
    setSwapMsg(null);
    try {
      const data = await api('/api/trade/swap', 'POST', { quoteId: quote.id, slippage: slippage / 100 });
      if (data.success) {
        const r = data.reward || {};
        setSwapMsg(r.amount > 0
          ? { type: 'reward', text: `Swap submitted! +${formatAmount(r.amount)} ${quote.toToken} bonus (${r.type === 'jackpot' ? '🎰 JACKPOT' : 'reward'}) · streak ${r.streak}` }
          : { type: 'ok', text: 'Swap submitted! No bonus this time. Try again for random token rewards.' });
        setFromAmount(''); setToAmount(''); setQuote(null);
        loadRewards();
      } else {
        setSwapMsg({ type: 'err', text: 'Swap failed: ' + data.error });
      }
    } catch (e) { setSwapMsg({ type: 'err', text: 'Swap error: ' + e.message }); }
    finally { setSwapLoading(false); }
  };

  const createOrder = async (e) => {
    e.preventDefault();
    setOrderMsg(null);
    try {
      await api('/api/trade/order', 'POST', {
        token: orderForm.token, side: orderForm.side,
        trigger_price: parseFloat(orderForm.trigger_price), amount: parseFloat(orderForm.amount),
      });
      setOrderForm(f => ({ ...f, trigger_price: '', amount: '' }));
      setOrderMsg({ type: 'ok', text: 'Order created — it will fill automatically when price hits the trigger.' });
      loadOrders();
    } catch (err) { setOrderMsg({ type: 'err', text: err.message }); }
  };

  const cancelOrder = async (id) => {
    try {
      await api('/api/trade/order/cancel', 'POST', { order_id: id });
      loadOrders();
    } catch (e) { setOrderMsg({ type: 'err', text: e.message }); }
  };

  const runBacktest = async (e) => {
    e.preventDefault();
    setBtLoading(true);
    setBtResult(null);
    try {
      const data = await api('/api/trade/backtest', 'POST', btForm);
      setBtResult(data.result);
    } catch (err) {
      setBtResult({ error: err.message });
    } finally { setBtLoading(false); }
  };

  const tokenOptions = tokens.filter(t => prices[t.symbol]?.price).map(t => ({ ...t, price: prices[t.symbol].price }));

  if (authLoading || tokensLoading) return (
    <div className="panel" style={{ textAlign: 'center', padding: 60, color: 'var(--text-dim)' }}>Loading trading interface...</div>
  );

  if (!authenticated) return (
    <div className="panel" style={{ textAlign: 'center', padding: 60 }}>
      <i className="fab fa-discord" style={{ fontSize: 48, color: 'var(--cyan)', marginBottom: 16, display: 'block' }}></i>
      <p style={{ color: 'var(--text-secondary)', fontSize: 16, marginBottom: 16 }}>Please log in to access trading.</p>
    </div>
  );

  const fromPrice = fromToken ? prices[fromToken.symbol]?.price : null;
  const toPrice = toToken ? prices[toToken.symbol]?.price : null;

  return (
    <>
      <div className="section-header" style={{ marginTop: 12 }}>
        <div className="section-icon" style={{ background: '#00ff8815', color: 'var(--emerald)' }}>
          <i className="fas fa-exchange-alt"></i>
        </div>
        <div className="section-title">DEX TRADING</div>
        <div className="section-desc">
          {connected ? <span style={{ color: 'var(--emerald)' }}><i className="fas fa-circle" style={{ fontSize: 6, marginRight: 4 }}></i>LIVE PRICES</span> : <span style={{ color: 'var(--text-dim)' }}><i className="fas fa-circle" style={{ fontSize: 6, marginRight: 4 }}></i>OFFLINE</span>}
        </div>
      </div>

      {rewards?.rewards && (rewards.rewards.streak > 0 || rewards.rewards.best_streak > 0) && (
        <div className="panel" style={{ display: 'flex', gap: 24, flexWrap: 'wrap', marginBottom: 16, alignItems: 'center' }}>
          <span style={{ fontFamily: 'var(--font-mono)', fontSize: 11, color: 'var(--gold)', letterSpacing: 1 }}>
            🎰 LUCKY STREAK: <b>{rewards.rewards.streak}</b>
          </span>
          <span style={{ fontFamily: 'var(--font-mono)', fontSize: 11, color: 'var(--text-dim)' }}>
            Best streak: <b style={{ color: 'var(--gold)' }}>{rewards.rewards.best_streak}</b>
          </span>
          <span style={{ fontFamily: 'var(--font-mono)', fontSize: 11, color: 'var(--text-dim)' }}>
            Total bonus: <b style={{ color: 'var(--emerald)' }}>{formatAmount(rewards.rewards.total_bonus)}</b>
          </span>
        </div>
      )}

      <div className="explore-tabs" style={{ marginBottom: 20 }}>
        <button className={`explore-tab${tab === 'swap' ? ' active' : ''}`} onClick={() => setTab('swap')}><i className="fas fa-arrow-right-arrow-left"></i> Swap</button>
        <button className={`explore-tab${tab === 'orders' ? ' active' : ''}`} onClick={() => setTab('orders')}><i className="fas fa-stopwatch"></i> Orders</button>
        <button className={`explore-tab${tab === 'arbitrage' ? ' active' : ''}`} onClick={() => setTab('arbitrage')}><i className="fas fa-scale-balanced"></i> Arbitrage</button>
        <button className={`explore-tab${tab === 'backtest' ? ' active' : ''}`} onClick={() => setTab('backtest')}><i className="fas fa-flask"></i> Backtest</button>
      </div>

      {tab === 'swap' && (
        <div className="grid-2" style={{ gap: 24 }}>
          <div className="panel" style={{ display: 'flex', flexDirection: 'column', height: '100%' }}>
            <div className="panel-title"><i className="fas fa-arrow-right"></i> SWAP <span style={{ fontSize: 10, color: 'var(--gold)', marginLeft: 8 }}>🎁 RANDOM TOKEN REWARDS</span></div>

            <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 12, marginBottom: 16 }}>
              <div>
                <label style={labelStyle}>FROM CHAIN</label>
                <select value={fromChain} onChange={e => { setFromChain(e.target.value); handleFromTokenChange(null); handleToTokenChange(null); }} style={{ ...fieldStyle, fontFamily: 'var(--font-body)' }}>
                  {CHAINS.map(c => <option key={c} value={c}>{CHAIN_INFO[c].emoji} {CHAIN_INFO[c].name}</option>)}
                </select>
              </div>
              <div>
                <label style={labelStyle}>TO CHAIN</label>
                <select value={toChain} onChange={e => { setToChain(e.target.value); handleFromTokenChange(null); handleToTokenChange(null); }} style={{ ...fieldStyle, fontFamily: 'var(--font-body)' }}>
                  {CHAINS.map(c => <option key={c} value={c}>{CHAIN_INFO[c].emoji} {CHAIN_INFO[c].name}</option>)}
                </select>
              </div>
            </div>

            <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 12, marginBottom: 16 }}>
              <div>
                <label style={labelStyle}>FROM TOKEN</label>
                <select value={fromToken?.symbol || ''} onChange={e => handleFromTokenChange(fromTokens.find(t => t.symbol === e.target.value) || null)} disabled={fromTokens.length === 0} style={{ ...fieldStyle, fontFamily: 'var(--font-body)' }}>
                  <option value="">Select token</option>
                  {fromTokens.map(t => <option key={t.symbol} value={t.symbol}>{t.emoji} {t.symbol} ({t.blockchain})</option>)}
                </select>
              </div>
              <div>
                <label style={labelStyle}>TO TOKEN</label>
                <select value={toToken?.symbol || ''} onChange={e => handleToTokenChange(toTokens.find(t => t.symbol === e.target.value) || null)} disabled={toTokens.length === 0} style={{ ...fieldStyle, fontFamily: 'var(--font-body)' }}>
                  <option value="">Select token</option>
                  {toTokens.map(t => <option key={t.symbol} value={t.symbol}>{t.emoji} {t.symbol} ({t.blockchain})</option>)}
                </select>
              </div>
            </div>

            <div style={{ display: 'flex', flexDirection: 'column', gap: 16, marginBottom: 16 }}>
              <div style={{ background: 'var(--bg-input)', border: '1px solid var(--border-dim)', borderRadius: 12, padding: 16 }}>
                <div style={{ display: 'flex', justifyContent: 'space-between', marginBottom: 8 }}>
                  <span style={{ fontFamily: 'var(--font-mono)', fontSize: 10, color: 'var(--text-dim)' }}>{fromToken?.symbol || 'FROM'}</span>
                  {fromPrice && <span style={{ fontFamily: 'var(--font-mono)', fontSize: 10, color: 'var(--cyan)' }}>${fromPrice.toFixed(6)}</span>}
                </div>
                <input type="number" value={fromAmount} onChange={handleFromAmountChange} placeholder="0.0" style={{ width: '100%', background: 'transparent', border: 'none', outline: 'none', color: 'var(--text-primary)', fontFamily: 'var(--font-display)', fontSize: 24, fontWeight: 700 }} />
                {fromToken && fromPrice && fromAmount && <div style={{ marginTop: 8, fontFamily: 'var(--font-mono)', fontSize: 11, color: 'var(--text-dim)' }}>≈ ${(Number(fromAmount) * fromPrice).toFixed(4)}</div>}
              </div>

              <button onClick={() => { const t = fromToken; handleFromTokenChange(toToken); handleToTokenChange(t); setFromChain(toChain); setToChain(fromChain); }} className="btn-secondary" style={{ padding: '8px', fontSize: 16 }} disabled={!fromToken || !toToken}>
                <i className="fas fa-exchange-alt"></i>
              </button>

              <div style={{ background: 'var(--bg-input)', border: '1px solid var(--border-dim)', borderRadius: 12, padding: 16 }}>
                <div style={{ display: 'flex', justifyContent: 'space-between', marginBottom: 8 }}>
                  <span style={{ fontFamily: 'var(--font-mono)', fontSize: 10, color: 'var(--text-dim)' }}>{toToken?.symbol || 'TO'}</span>
                  {toPrice && <span style={{ fontFamily: 'var(--font-mono)', fontSize: 10, color: 'var(--cyan)' }}>${toPrice.toFixed(6)}</span>}
                </div>
                <input type="text" value={toAmount} readOnly style={{ width: '100%', background: 'transparent', border: 'none', outline: 'none', color: 'var(--text-primary)', fontFamily: 'var(--font-display)', fontSize: 24, fontWeight: 700 }} />
                {toToken && toPrice && toAmount && <div style={{ marginTop: 8, fontFamily: 'var(--font-mono)', fontSize: 11, color: 'var(--text-dim)' }}>≈ ${(Number(toAmount) * toPrice).toFixed(4)}</div>}
              </div>
            </div>

            {quote && (
              <div style={{ background: '#00ff8812', border: '1px solid #00ff8830', borderRadius: 8, padding: 12, marginBottom: 16 }}>
                <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 8, fontFamily: 'var(--font-mono)', fontSize: 11 }}>
                  <div><span style={{ color: 'var(--text-dim)' }}>Rate:</span> <span style={{ color: 'var(--emerald)' }}>{quote.rate.toFixed(8)}</span></div>
                  <div><span style={{ color: 'var(--text-dim)' }}>Fee:</span> <span style={{ color: 'var(--gold)' }}>{quote.feePercent}% ({quote.feeAmount} {quote.feeToken})</span></div>
                  <div><span style={{ color: 'var(--text-dim)' }}>Min Received:</span> <span style={{ color: 'var(--emerald)' }}>{quote.minReceived.toFixed(6)} {toToken?.symbol}</span></div>
                  <div><span style={{ color: 'var(--text-dim)' }}>Route:</span> <span style={{ color: 'var(--cyan)' }}>{quote.route}</span></div>
                </div>
              </div>
            )}

            {swapMsg && (
              <div style={{ marginBottom: 16, padding: 12, borderRadius: 8, background: swapMsg.type === 'err' ? '#ff335512' : swapMsg.type === 'reward' ? '#ffd70012' : '#00ff8812', border: `1px solid ${swapMsg.type === 'err' ? '#ff335530' : swapMsg.type === 'reward' ? '#ffd70030' : '#00ff8830'}`, fontFamily: 'var(--font-mono)', fontSize: 12, color: swapMsg.type === 'err' ? 'var(--red)' : swapMsg.type === 'reward' ? 'var(--gold)' : 'var(--emerald)' }}>
                {swapMsg.text}
              </div>
            )}

            <div style={{ marginBottom: 16 }}>
              <label style={labelStyle}>SLIPPAGE TOLERANCE: <span style={{ color: 'var(--gold)' }}>{slippage}%</span></label>
              <input type="range" min="0.1" max="5" step="0.1" value={slippage} onChange={e => setSlippage(Number(e.target.value))} style={{ width: '100%', accentColor: 'var(--cyan)' }} />
            </div>

            <button onClick={handleSwap} disabled={!quote || swapLoading || !fromAmount} className="btn-primary" style={{ width: '100%', padding: 16, fontSize: 16, fontWeight: 800 }}>
              {swapLoading ? <><i className="fas fa-circle-notch fa-spin" style={{ marginRight: 8 }}></i> PROCESSING...</> : quote ? <><i className="fas fa-swap-alt" style={{ marginRight: 8 }}></i> SWAP {quote.fromAmount} {fromToken?.symbol} → {quote.toAmount.toFixed(4)} {toToken?.symbol}</> : <><i className="fas fa-swap-alt" style={{ marginRight: 8 }}></i> SELECT TOKENS & ENTER AMOUNT</>}
            </button>

            <div style={{ marginTop: 12, textAlign: 'center', fontFamily: 'var(--font-mono)', fontSize: 10, color: 'var(--text-dim)' }}>
              Powered by Alcor (WAX) • 1inch (EVM) • 0.5% protocol fee • 🎰 35% chance of token bonus, 7% jackpot
            </div>
          </div>

          <div className="panel" style={{ display: 'flex', flexDirection: 'column', height: '100%' }}>
            <div className="panel-title"><i className="fas fa-chart-line"></i> PRICE CHARTS</div>

            <div style={{ marginBottom: 16 }}>
              <label style={labelStyle}>SELECT PAIR</label>
              <select value={fromToken?.symbol + '/' + toToken?.symbol || ''} onChange={e => { const [f, t] = e.target.value.split('/'); if (f) handleFromTokenChange(tokens.find(x => x.symbol === f) || null); if (t) handleToTokenChange(tokens.find(x => x.symbol === t) || null); }} style={{ ...fieldStyle, fontFamily: 'var(--font-body)' }}>
                <option value="">Select tokens above to view chart</option>
                {tokenOptions.map(t => <option key={t.symbol} value={`${t.symbol}/WAX`}>{t.emoji} {t.symbol}/WAX</option>)}
                {tokenOptions.map(t => <option key={'r' + t.symbol} value={`WAX/${t.symbol}`}>WAX/{t.emoji} {t.symbol}</option>)}
              </select>
            </div>

            <div style={{ height: 300, flex: 1 }}>
              {fromToken && toToken && priceHistory[fromToken.symbol] ? (
                <Line data={{ labels: priceHistory[fromToken.symbol]?.labels || [], datasets: [{ label: `${fromToken.symbol} Price`, data: priceHistory[fromToken.symbol]?.prices || [], borderColor: '#6ee7f0', backgroundColor: '#00d4ff15', fill: true, tension: 0.3, pointRadius: 0, pointHoverRadius: 4 }] }} options={chartOpts} />
              ) : (
                <div style={{ height: '100%', display: 'flex', alignItems: 'center', justifyContent: 'center', color: 'var(--text-dim)' }}>
                  <i className="fas fa-chart-line" style={{ fontSize: 32, marginBottom: 12, display: 'block' }}></i>
                  <p>Select a trading pair to view price history</p>
                </div>
              )}
            </div>

            <div style={{ marginTop: 16, paddingTop: 16, borderTop: '1px solid var(--border-dim)' }}>
              <div className="panel-title"><i className="fas fa-bolt"></i> QUICK SWAP PAIRS</div>
              <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit,minmax(140px,1fr))', gap: 8 }}>
                {[{ from: 'WAX', to: 'NOVO', chain: 'wax' }, { from: 'WAX', to: 'SHIT', chain: 'wax' }, { from: 'BNB', to: 'WAX', chain: 'bnb' }, { from: 'MATIC', to: 'WAX', chain: 'polygon' }].map((pair, i) => (
                  <button key={i} onClick={() => { const f = tokens.find(t => t.symbol === pair.from && t.blockchain === pair.chain); const t = tokens.find(x => x.symbol === pair.to && x.blockchain === pair.chain); if (f) handleFromTokenChange(f); if (t) handleToTokenChange(t); setFromChain(pair.chain); setToChain(pair.chain); }} className="btn-secondary" style={{ padding: '10px 12px', fontSize: 12, justifyContent: 'center' }}>
                    {pair.from} → {pair.to}
                  </button>
                ))}
              </div>
            </div>
          </div>
        </div>
      )}

      {tab === 'orders' && (
        <div className="grid-2" style={{ gap: 24 }}>
          <div className="panel">
            <div className="panel-title"><i className="fas fa-stopwatch"></i> NEW ORDER</div>
            <p style={{ fontSize: 12, color: 'var(--text-dim)', marginBottom: 16 }}>
              Create a simulated stop-loss, take-profit or limit order. It fills automatically (every ~20s) when the price crosses your trigger, with random token rewards.
            </p>
            <form onSubmit={createOrder} style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
              <Field label="TOKEN">
                <select value={orderForm.token} onChange={e => setOrderForm(f => ({ ...f, token: e.target.value }))} style={{ ...fieldStyle, fontFamily: 'var(--font-body)' }} required>
                  <option value="">Select token</option>
                  {tokenOptions.map(t => <option key={t.symbol} value={t.symbol}>{t.emoji} {t.symbol} — ${t.price.toFixed(6)}</option>)}
                </select>
              </Field>
              <Field label="ORDER TYPE">
                <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 8 }}>
                  {ORDER_SIDES.map(s => (
                    <button key={s.id} type="button" onClick={() => setOrderForm(f => ({ ...f, side: s.id }))} className="btn-secondary" style={{ padding: '10px', fontSize: 12, justifyContent: 'center', border: orderForm.side === s.id ? '1px solid var(--cyan)' : undefined, color: orderForm.side === s.id ? 'var(--cyan)' : undefined }}>
                      <i className={`fas ${s.icon}`} style={{ marginRight: 6 }}></i> {s.label}
                    </button>
                  ))}
                </div>
              </Field>
              <Field label="TRIGGER PRICE (USD)">
                <input type="number" step="any" value={orderForm.trigger_price} onChange={e => setOrderForm(f => ({ ...f, trigger_price: e.target.value }))} style={fieldStyle} placeholder="e.g., 0.0015" required />
              </Field>
              <Field label="AMOUNT (tokens)">
                <input type="number" step="any" value={orderForm.amount} onChange={e => setOrderForm(f => ({ ...f, amount: e.target.value }))} style={fieldStyle} placeholder="e.g., 500" required />
              </Field>
              <button type="submit" className="btn-primary" style={{ width: 'fit-content' }}><i className="fas fa-plus" style={{ marginRight: 8 }}></i> CREATE ORDER</button>
            </form>
            {orderMsg && <div style={{ marginTop: 12, padding: 12, borderRadius: 8, background: orderMsg.type === 'err' ? '#ff335512' : '#00ff8812', border: `1px solid ${orderMsg.type === 'err' ? '#ff335530' : '#00ff8830'}`, fontFamily: 'var(--font-mono)', fontSize: 12, color: orderMsg.type === 'err' ? 'var(--red)' : 'var(--emerald)' }}>{orderMsg.text}</div>}
          </div>

          <div className="panel" style={{ padding: 0, overflow: 'hidden' }}>
            <div className="panel-title" style={{ padding: 16, margin: 0, borderBottom: '1px solid var(--border-dim)' }}><i className="fas fa-list"></i> MY ORDERS</div>
            <div style={{ overflowX: 'auto' }}>
              <table className="explore-table" style={{ minWidth: 640 }}>
                <thead><tr><th>Token</th><th>Type</th><th>Trigger</th><th>Amount</th><th>Status</th><th></th></tr></thead>
                <tbody>
                  {orders.map(o => (
                    <tr key={o._id} className="explore-row">
                      <td className="explore-cell"><b>{o.token}</b></td>
                      <td className="explore-cell">{ORDER_SIDES.find(s => s.id === o.side)?.label || o.side}</td>
                      <td className="explore-cell mono-xs">${Number(o.trigger_price).toFixed(6)}</td>
                      <td className="explore-cell">{formatAmount(o.amount)}</td>
                      <td className="explore-cell"><span className={`tx-badge ${o.status === 'filled' ? 'tip' : o.status === 'cancelled' ? 'unknown' : 'vote'}`}>{String(o.status).toUpperCase()}</span></td>
                      <td className="explore-cell">
                        {o.status === 'active' && <button className="copy-btn" onClick={() => cancelOrder(o._id)} title="Cancel"><i className="fas fa-times" style={{ color: 'var(--red)' }}></i></button>}
                      </td>
                    </tr>
                  ))}
                  {orders.length === 0 && <tr><td colSpan={6} style={{ textAlign: 'center', padding: 24, color: 'var(--text-dim)' }}>No orders yet</td></tr>}
                </tbody>
              </table>
            </div>
          </div>
        </div>
      )}

      {tab === 'arbitrage' && (
        <div className="panel">
          <div className="panel-title"><i className="fas fa-scale-balanced"></i> SIMULATED ARBITRAGE <span style={{ fontSize: 10, color: 'var(--text-dim)', marginLeft: 8 }}>WAX/USD TRIANGULAR · UPDATED ON LOAD</span></div>
          {arbLoading && !arbData ? (
            <div style={{ textAlign: 'center', padding: 40, color: 'var(--text-dim)' }}><i className="fas fa-circle-notch fa-spin"></i> Scanning markets...</div>
          ) : arbData?.opportunities?.length ? (
            <>
              <p style={{ fontSize: 12, color: 'var(--text-dim)', marginBottom: 12 }}>
                Live WAX/USD: <b style={{ color: 'var(--cyan)' }}>${Number(arbData.wax_usd).toFixed(4)}</b> — opportunities below are simulated (net of 0.5% fee).
              </p>
              <div style={{ overflowX: 'auto' }}>
                <table className="explore-table" style={{ minWidth: 720 }}>
                  <thead><tr><th>Token</th><th>USD Price</th><th>WAX Price</th><th>Implied WAX/USD</th><th>Market WAX/USD</th><th>Spread</th><th>Net Profit</th><th>Route</th></tr></thead>
                  <tbody>
                    {arbData.opportunities.map(o => (
                      <tr key={o.token} className="explore-row">
                        <td className="explore-cell"><b>{o.token}</b></td>
                        <td className="explore-cell mono-xs">${Number(o.usd_price).toFixed(6)}</td>
                        <td className="explore-cell mono-xs">{formatAmount(o.wax_price)} WAX</td>
                        <td className="explore-cell mono-xs">${Number(o.implied_wax_usd).toFixed(4)}</td>
                        <td className="explore-cell mono-xs">${Number(o.market_wax_usd).toFixed(4)}</td>
                        <td className="explore-cell"><span style={{ color: Math.abs(o.spread_pct) > 1 ? 'var(--emerald)' : 'var(--gold)' }}>{o.spread_pct > 0 ? '+' : ''}{o.spread_pct}%</span></td>
                        <td className="explore-cell"><span style={{ color: 'var(--emerald)' }}>+{o.net_profit_pct}%</span></td>
                        <td className="explore-cell mono-xs">{o.route}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <button className="btn-secondary" onClick={refetchArb} style={{ marginTop: 12, width: 'fit-content' }}><i className="fas fa-sync" style={{ marginRight: 8 }}></i> RESCAN</button>
            </>
          ) : (
            <div style={{ textAlign: 'center', padding: 40, color: 'var(--text-dim)' }}>
              <i className="fas fa-scale-balanced" style={{ fontSize: 32, marginBottom: 12, display: 'block' }}></i>
              <p>{arbData?.error ? arbData.error : 'No arbitrage opportunities found right now.'}</p>
              <button className="btn-secondary" onClick={refetchArb} style={{ marginTop: 12 }}><i className="fas fa-sync" style={{ marginRight: 8 }}></i> RESCAN</button>
            </div>
          )}
        </div>
      )}

      {tab === 'backtest' && (
        <div className="grid-2" style={{ gap: 24 }}>
          <div className="panel">
            <div className="panel-title"><i className="fas fa-flask"></i> BACKTEST</div>
            <p style={{ fontSize: 12, color: 'var(--text-dim)', marginBottom: 16 }}>Test a simple strategy over the stored price history and see its simulated performance.</p>
            <form onSubmit={runBacktest} style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
              <Field label="TOKEN">
                <select value={btForm.symbol} onChange={e => setBtForm(f => ({ ...f, symbol: e.target.value }))} style={{ ...fieldStyle, fontFamily: 'var(--font-body)' }} required>
                  <option value="">Select token</option>
                  {tokens.map(t => <option key={t.symbol} value={t.symbol}>{t.emoji} {t.symbol}</option>)}
                </select>
              </Field>
              <Field label="STRATEGY">
                {BT_STRATEGIES.map(s => (
                  <label key={s.id} style={{ display: 'flex', alignItems: 'flex-start', gap: 10, padding: '10px 12px', marginBottom: 8, borderRadius: 8, background: btForm.strategy === s.id ? 'var(--cyan-glow)' : 'var(--bg-input)', border: `1px solid ${btForm.strategy === s.id ? 'var(--cyan)' : 'var(--border-dim)'}`, cursor: 'pointer' }}>
                    <input type="radio" name="strategy" checked={btForm.strategy === s.id} onChange={() => setBtForm(f => ({ ...f, strategy: s.id }))} style={{ marginTop: 3 }} />
                    <span>
                      <b style={{ fontSize: 13, color: 'var(--text-primary)' }}>{s.label}</b>
                      <div style={{ fontSize: 11, color: 'var(--text-dim)' }}>{s.desc}</div>
                    </span>
                  </label>
                ))}
              </Field>
              {btForm.strategy === 'dip_buy' && (
                <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 12 }}>
                  <Field label="DIP % (buy)"><input type="number" step="any" value={btForm.dip_pct} onChange={e => setBtForm(f => ({ ...f, dip_pct: e.target.value }))} style={fieldStyle} /></Field>
                  <Field label="TAKE % (sell)"><input type="number" step="any" value={btForm.take_pct} onChange={e => setBtForm(f => ({ ...f, take_pct: e.target.value }))} style={fieldStyle} /></Field>
                </div>
              )}
              {btForm.strategy === 'ma_cross' && (
                <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 12 }}>
                  <Field label="FAST MA"><input type="number" min="2" value={btForm.fast} onChange={e => setBtForm(f => ({ ...f, fast: e.target.value }))} style={fieldStyle} /></Field>
                  <Field label="SLOW MA"><input type="number" min="5" value={btForm.slow} onChange={e => setBtForm(f => ({ ...f, slow: e.target.value }))} style={fieldStyle} /></Field>
                </div>
              )}
              <button type="submit" disabled={btLoading} className="btn-primary" style={{ width: 'fit-content' }}>{btLoading ? <><i className="fas fa-circle-notch fa-spin" style={{ marginRight: 8 }}></i> RUNNING...</> : <><i className="fas fa-play" style={{ marginRight: 8 }}></i> RUN BACKTEST</>}</button>
            </form>
          </div>

          <div className="panel">
            <div className="panel-title"><i className="fas fa-chart-line"></i> RESULTS</div>
            {btResult?.error ? (
              <div style={{ textAlign: 'center', padding: 40, color: 'var(--red)' }}>{btResult.error}</div>
            ) : btResult ? (
              <>
                <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit,minmax(120px,1fr))', gap: 10, marginBottom: 16 }}>
                  {[
                    { label: 'Return', value: `${btResult.total_return_pct > 0 ? '+' : ''}${btResult.total_return_pct}%`, color: btResult.total_return_pct >= 0 ? 'var(--emerald)' : 'var(--red)' },
                    { label: 'Trades', value: btResult.trades },
                    { label: 'Win Rate', value: `${btResult.win_rate}%` },
                    { label: 'Max Drawdown', value: `-${btResult.max_drawdown_pct}%`, color: 'var(--gold)' },
                    { label: 'Points', value: btResult.points },
                  ].map((s, i) => (
                    <div key={i} style={{ background: 'var(--bg-input)', border: '1px solid var(--border-dim)', borderRadius: 8, padding: 12, textAlign: 'center' }}>
                      <div style={{ fontFamily: 'var(--font-mono)', fontSize: 10, color: 'var(--text-dim)', letterSpacing: 1 }}>{s.label}</div>
                      <div style={{ fontFamily: 'var(--font-display)', fontSize: 16, fontWeight: 800, color: s.color || 'var(--cyan)' }}>{s.value}</div>
                    </div>
                  ))}
                </div>
                <div style={{ height: 260 }}>
                  <Line data={{ labels: btResult.equity?.labels || [], datasets: [{ label: 'Equity (1000 start)', data: btResult.equity?.values || [], borderColor: '#7fe0b4', backgroundColor: '#00ff8815', fill: true, tension: 0.3, pointRadius: 0, pointHoverRadius: 4 }] }} options={chartOpts} />
                </div>
                <div style={{ marginTop: 10, textAlign: 'center', fontFamily: 'var(--font-mono)', fontSize: 10, color: 'var(--text-dim)' }}>
                  {btResult.symbol} · {BT_STRATEGIES.find(s => s.id === btResult.strategy)?.label || btResult.strategy} · simulated, not financial advice
                </div>
              </>
            ) : (
              <div style={{ textAlign: 'center', padding: 40, color: 'var(--text-dim)' }}>
                <i className="fas fa-flask" style={{ fontSize: 32, marginBottom: 12, display: 'block' }}></i>
                <p>Run a backtest to see simulated performance.</p>
              </div>
            )}
          </div>
        </div>
      )}

      <section style={{ marginTop: 24 }}>
        <div className="section-header">
          <div className="section-icon" style={{ background: '#ffd70015', color: 'var(--gold)' }}><i className="fas fa-history"></i></div>
          <div className="section-title">TRADE HISTORY</div>
          <div className="section-desc">YOUR SWAPS & FILLED ORDERS</div>
        </div>
        <div className="panel" style={{ padding: 0, overflow: 'hidden' }}>
          <TradeHistoryTable userId={authenticated ? '' : null} />
        </div>
      </section>
    </>
  );
}

function TradeHistoryTable() {
  const { data, loading } = useApi('/api/user/trades');
  if (loading) return <div style={{ textAlign: 'center', padding: 40, color: 'var(--text-dim)' }}><i className="fas fa-circle-notch fa-spin"></i> Loading history...</div>;
  const trades = data?.trades || [];
  if (trades.length === 0) return <div style={{ textAlign: 'center', padding: 40, color: 'var(--text-dim)' }}>No trades yet — your swaps and filled orders will appear here.</div>;
  return (
    <div style={{ overflowX: 'auto' }}>
      <table className="explore-table" style={{ minWidth: 720 }}>
        <thead><tr><th>Time</th><th>Type</th><th>Pair</th><th>Amount</th><th>Reward</th><th>Status</th></tr></thead>
        <tbody>
          {trades.map((t, i) => (
            <tr key={t.tx_hash || i} className="explore-row">
              <td className="explore-cell mono-xs">{t.created_at ? String(t.created_at).slice(0, 16).replace('T', ' ') : '—'}</td>
              <td className="explore-cell">{t.type === 'order' ? (t.side || 'order').toUpperCase() : 'SWAP'}</td>
              <td className="explore-cell">{t.from_token ? `${t.from_token} → ${t.to_token}` : (t.token || '')}</td>
              <td className="explore-cell mono-xs">{formatAmount(t.to_amount || t.amount)} {t.to_token || t.token}</td>
              <td className="explore-cell">{t.reward_amount > 0 ? <span style={{ color: 'var(--gold)' }}>+{formatAmount(t.reward_amount)} {t.to_token || t.token}{t.reward_type === 'jackpot' ? ' 🎰' : ''}</span> : '—'}</td>
              <td className="explore-cell"><span className={`tx-badge ${t.status === 'filled' ? 'tip' : 'vote'}`}>{String(t.status || 'submitted').toUpperCase()}</span></td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
