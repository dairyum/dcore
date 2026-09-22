import { useAuth } from '../hooks/AuthContext';
import { useApi } from '../hooks/useApi';
import { useWebSocket } from '../hooks/useWebSocket';

export default function NFTs() {
  const { authenticated, loading: authLoading } = useAuth();
  const { data, loading } = useApi(authenticated ? '/api/user/nfts' : null);
  const { prices, connected } = useWebSocket();

  if (authLoading || (authenticated && loading)) return (
    <div className="panel" style={{ textAlign: 'center', padding: 60, color: 'var(--text-dim)' }}>Loading NFTs...</div>
  );

  if (!authenticated) return (
    <div className="panel" style={{ textAlign: 'center', padding: 60 }}>
      <i className="fab fa-discord" style={{ fontSize: 48, color: 'var(--cyan)', marginBottom: 16, display: 'block' }}></i>
      <p style={{ color: 'var(--text-secondary)', fontSize: 16, marginBottom: 16 }}>Please log in to view your NFTs.</p>
    </div>
  );

  const nfts = data?.nfts || [];
  const collections = data?.collections || [];
  const marketplace = data?.marketplace || [];

  return (
    <>
      <div className="section-header" style={{ marginTop: 12 }}>
        <div className="section-icon" style={{ background: '#a855f715', color: 'var(--purple)' }}>
          <i className="fas fa-images"></i>
        </div>
        <div className="section-title">NFT PORTFOLIO</div>
        <div className="section-desc">
          {connected ? <span style={{color: 'var(--emerald)'}}><i className="fas fa-circle" style={{fontSize: 6, marginRight: 4}}></i>LIVE</span> : <span style={{color: 'var(--text-dim)'}}><i className="fas fa-circle" style={{fontSize: 6, marginRight: 4}}></i>OFFLINE</span>}
        </div>
      </div>

      <div className="stats-row" style={{ gridTemplateColumns: 'repeat(auto-fit,minmax(130px,1fr))' }}>
        <div className="stat-card purple">
          <div className="stat-icon"><i className="fas fa-images"></i></div>
          <div className="stat-value">{nfts.length}</div>
          <div className="stat-label">Total NFTs</div>
        </div>
        <div className="stat-card cyan">
          <div className="stat-icon"><i className="fas fa-layer-group"></i></div>
          <div className="stat-value">{collections.length}</div>
          <div className="stat-label">Collections</div>
        </div>
        <div className="stat-card gold">
          <div className="stat-icon"><i className="fas fa-store"></i></div>
          <div className="stat-value">{marketplace.length}</div>
          <div className="stat-label">Listings</div>
        </div>
        <div className="stat-card emerald">
          <div className="stat-icon"><i className="fas fa-dollar-sign"></i></div>
          <div className="stat-value">
            ${nfts.reduce((sum, n) => sum + (n.estimated_value || 0), 0).toFixed(2)}
          </div>
          <div className="stat-label">Est. Value</div>
        </div>
      </div>

      <div className="grid-2">
        <div className="panel">
          <div className="panel-title"><i className="fas fa-images"></i> YOUR NFTS</div>
          {nfts.length === 0 ? (
            <div style={{ textAlign: 'center', padding: 40, color: 'var(--text-dim)' }}>
              <i className="fas fa-images" style={{ fontSize: 32, marginBottom: 12, display: 'block' }}></i>
              <p>No NFTs found. Check AtomicHub or NeftyBlocks for WAX NFTs.</p>
            </div>
          ) : (
            <div className="nft-grid" style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill,minmax(160px,1fr))', gap: 16 }}>
              {nfts.slice(0, 20).map((nft, i) => (
                <div key={i} className="nft-card" style={{ background: 'var(--bg-input)', border: '1px solid var(--border-dim)', borderRadius: 12, overflow: 'hidden', transition: 'all 0.3s' }}>
                  <div style={{ aspectRatio: '1', background: 'var(--bg-dark)', display: 'flex', alignItems: 'center', justifyContent: 'center', overflow: 'hidden' }}>
                    {nft.img && (
                      <img src={nft.img} alt={nft.name} style={{ width: '100%', height: '100%', objectFit: 'cover' }} />
                    )}
                    {!nft.img && <i className="fas fa-image" style={{ fontSize: 32, color: 'var(--text-dim)' }}></i>}
                  </div>
                  <div style={{ padding: 12 }}>
                    <div style={{ fontFamily: 'var(--font-display)', fontSize: 11, fontWeight: 700, color: 'var(--text-primary)', whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>
                      {nft.name || `Asset #${nft.asset_id}`}
                    </div>
                    <div style={{ fontFamily: 'var(--font-mono)', fontSize: 9, color: 'var(--text-dim)', marginTop: 4 }}>
                      {nft.collection_name} • #{nft.template_id}
                    </div>
                    <div style={{ display: 'flex', justifyContent: 'space-between', marginTop: 8, fontFamily: 'var(--font-mono)', fontSize: 10 }}>
                      <span style={{ color: 'var(--purple)' }}>{nft.schema_name}</span>
                      {nft.estimated_value && (
                        <span style={{ color: 'var(--gold)' }}>${nft.estimated_value.toFixed(2)}</span>
                      )}
                    </div>
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>

        <div className="panel">
          <div className="panel-title"><i className="fas fa-layer-group"></i> COLLECTIONS</div>
          {collections.length === 0 ? (
            <div style={{ textAlign: 'center', padding: 40, color: 'var(--text-dim)' }}>
              <i className="fas fa-layer-group" style={{ fontSize: 32, marginBottom: 12, display: 'block' }}></i>
              <p>No collections data.</p>
            </div>
          ) : (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
              {collections.slice(0, 15).map((col, i) => (
                <div key={i} style={{ display: 'flex', alignItems: 'center', gap: 12, padding: '12px 0', borderBottom: '1px solid var(--line)' }}>
                  <div style={{ width: 48, height: 48, borderRadius: 8, background: 'var(--bg-input)', display: 'flex', alignItems: 'center', justifyContent: 'center', overflow: 'hidden' }}>
                    {col.img ? <img src={col.img} alt={col.name} style={{ width: '100%', height: '100%', objectFit: 'cover' }} /> : <i className="fas fa-cube" style={{ color: 'var(--purple)' }}></i>}
                  </div>
                  <div style={{ flex: 1, minWidth: 0 }}>
                    <div style={{ fontFamily: 'var(--font-display)', fontSize: 12, fontWeight: 700, color: 'var(--text-primary)', whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>
                      {col.name}
                    </div>
                    <div style={{ fontFamily: 'var(--font-mono)', fontSize: 9, color: 'var(--text-dim)' }}>
                      {col.author} • {col.nft_count || 0} NFTs
                    </div>
                  </div>
                  <div style={{ textAlign: 'right' }}>
                    <div style={{ fontFamily: 'var(--font-mono)', fontSize: 11, color: 'var(--cyan)', fontWeight: 700 }}>
                      {col.owned_count || 0} owned
                    </div>
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>
      </div>

      <section style={{ marginTop: 24 }}>
        <div className="section-header">
          <div className="section-icon" style={{ background: '#ffd70015', color: 'var(--gold)' }}><i className="fas fa-store"></i></div>
          <div className="section-title">MARKETPLACE LISTINGS</div>
          <div className="section-desc">ACTIVE ORDERS</div>
        </div>
        <div className="panel">
          {marketplace.length === 0 ? (
            <div style={{ textAlign: 'center', padding: 40, color: 'var(--text-dim)' }}>
              <i className="fas fa-store" style={{ fontSize: 32, marginBottom: 12, display: 'block' }}></i>
              <p>No active marketplace listings.</p>
            </div>
          ) : (
            <table className="ranking-table">
              <thead>
                <tr>
                  <th>NFT</th>
                  <th>Collection</th>
                  <th>Price</th>
                  <th>Seller</th>
                  <th>Expires</th>
                </tr>
              </thead>
              <tbody>
                {marketplace.slice(0, 20).map((listing, i) => (
                  <tr key={i}>
                    <td>
                      <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                        {listing.img && <img src={listing.img} alt="" style={{ width: 32, height: 32, borderRadius: 4, objectFit: 'cover' }} />}
                        <span style={{ fontFamily: 'var(--font-mono)', fontSize: 11, color: 'var(--text-secondary)' }}>
                          #{listing.asset_id}
                        </span>
                      </div>
                    </td>
                    <td style={{ fontFamily: 'var(--font-display)', fontSize: 11, color: 'var(--purple)' }}>{listing.collection_name}</td>
                    <td style={{ fontFamily: 'var(--font-mono)', fontSize: 12, fontWeight: 700, color: 'var(--gold)' }}>
                      {listing.price} {listing.currency}
                    </td>
                    <td style={{ fontFamily: 'var(--font-mono)', fontSize: 10, color: 'var(--text-dim)' }}>
                      {listing.seller?.slice(0, 12)}...
                    </td>
                    <td style={{ fontFamily: 'var(--font-mono)', fontSize: 10, color: 'var(--text-dim)' }}>
                      {listing.expires_at ? new Date(listing.expires_at).toLocaleDateString() : 'N/A'}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>
      </section>
    </>
  );
}