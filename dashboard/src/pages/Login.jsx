import { SatelliteHero } from '../components/LunarEffects'
import { useAuth } from '../hooks/AuthContext'

export default function Login() {
  const { login } = useAuth()
  const urlParams = new URLSearchParams(window.location.search)
  const error = urlParams.get('error')

  const errorMessages = {
    denied: 'Has denegado la autorización de Discord. Inténtalo de nuevo.',
    state_mismatch: 'Error de verificación de seguridad. Inténtalo de nuevo.',
    no_code: 'No se recibió el código de autorización.',
    token_failed: 'Error al intercambiar el token de Discord.',
    user_failed: 'Error al obtener la información de usuario de Discord.',
  }

  return (
    <SatelliteHero>
      <small>DCORE</small>
      <h1>Iniciar sesión</h1>
      <p>Conecta Discord para acceder a tu billetera, tus recompensas y las herramientas del servidor.</p>
      {error && <p role="alert">{errorMessages[error] || 'Error de autenticación.'}</p>}
      <button onClick={login} className="orbit-primary">Continuar con Discord →</button>
    </SatelliteHero>
  )
}
