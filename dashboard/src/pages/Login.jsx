import { useAuth } from '../hooks/AuthContext'

export default function Login() {
  const { login } = useAuth()
  const urlParams = new URLSearchParams(window.location.search)
  const error = urlParams.get('error')

  const errorMessages = {
    denied: 'Haz denegado la autorización de Discord. Inténtalo de nuevo.',
    state_mismatch: 'Error de verificación de seguridad. Inténtalo de nuevo.',
    no_code: 'No se recibió el código de autorización.',
    token_failed: 'Error al intercambiar el token de Discord.',
    user_failed: 'Error al obtener la información de usuario de Discord.',
  }

  return (
    <div style={{ minHeight: '75vh', display: 'flex', alignItems: 'center', justifyContent: 'center', padding: '20px 0' }}>
      <div className="panel" style={{ maxWidth: 500, width: '100%', textAlign: 'center', padding: '52px 36px', position: 'relative', overflow: 'hidden' }}>
        <div style={{ width: 88, height: 88, margin: '0 auto 24px', borderRadius: 24, background: 'linear-gradient(135deg, rgba(88, 101, 242, 0.25), rgba(0, 240, 255, 0.2))', border: '1px solid rgba(88, 101, 242, 0.45)', display: 'flex', alignItems: 'center', justifyContent: 'center', boxShadow: '0 0 40px rgba(88, 101, 242, 0.4)', transform: 'translateZ(10px)' }}>
          <i className="fab fa-discord" style={{ fontSize: 44, color: '#5865f2', filter: 'drop-shadow(0 0 12px rgba(88, 101, 242, 0.7))' }}></i>
        </div>

        <h2 style={{ fontFamily: 'var(--font-display)', fontSize: 24, fontWeight: 900, letterSpacing: 2, color: '#fff', marginBottom: 10 }}>
          CONECTAR CON DISCORD
        </h2>
        <p style={{ color: 'var(--text-secondary)', fontSize: 14, lineHeight: 1.6, marginBottom: 28, maxWidth: 400, marginInline: 'auto' }}>
          Inicia sesión para acceder a tu billetera multichain, estadísticas de minería, comandos administrativos y constructor de embeds.
        </p>

        {error && (
          <div style={{ background: 'rgba(255, 51, 85, 0.15)', border: '1px solid rgba(255, 51, 85, 0.4)', borderRadius: 12, padding: 14, marginBottom: 24, color: 'var(--red)', fontFamily: 'var(--font-mono)', fontSize: 12 }}>
            <i className="fas fa-exclamation-triangle" style={{ marginRight: 8 }}></i>
            {errorMessages[error] || 'Ocurrió un error inesperado al autenticar.'}
          </div>
        )}

        <button onClick={login} className="btn-discord" style={{ width: '100%', justifyContent: 'center', padding: '15px 28px', fontSize: 15 }}>
          <i className="fab fa-discord" style={{ fontSize: 18 }}></i> Iniciar Sesión con Discord
        </button>

        <div style={{ marginTop: 28, borderTop: '1px solid var(--border-dim)', paddingTop: 20, display: 'flex', flexDirection: 'column', gap: 6 }}>
          <p style={{ fontFamily: 'var(--font-mono)', fontSize: 10, color: 'var(--text-dim)', letterSpacing: 1.2 }}>
            <i className="fas fa-shield-halved" style={{ color: 'var(--cyan)', marginRight: 6 }}></i>
            SOLO SOLICITAMOS PERMISOS DE IDENTIFICACIÓN BÁSICA
          </p>
          <p style={{ fontFamily: 'var(--font-mono)', fontSize: 10, color: 'var(--text-dim)', letterSpacing: 1.2 }}>
            <i className="fas fa-lock" style={{ color: 'var(--emerald)', marginRight: 6 }}></i>
            CONEXIÓN SEGURA OAUTH2 DE DISCORD
          </p>
        </div>
      </div>
    </div>
  )
}
