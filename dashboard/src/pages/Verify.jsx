import { useState, useEffect } from 'react'
import { useParams, Link } from 'react-router-dom'

export default function Verify() {
    const { token } = useParams()
    const [data, setData] = useState(null)
    const [loading, setLoading] = useState(true)
    const [confirming, setConfirming] = useState(false)
    const [result, setResult] = useState(null)
    const [error, setError] = useState(null)

    useEffect(() => {
        if (!token) {
            setLoading(false)
            return
        }
        (async () => {
            try {
                const res = await fetch(`/api/verify/${token}`)
                const json = await res.json()
                setData(json)
            } catch {
                setError('Failed to connect to server')
            } finally {
                setLoading(false)
            }
        })()
    }, [token])

    const handleConfirm = async () => {
        setConfirming(true)
        setError(null)
        try {
            const res = await fetch(`/api/verify/${token}`, { method: 'POST' })
            const json = await res.json()
            setResult(json)
        } catch {
            setError('Failed to connect to server')
        } finally {
            setConfirming(false)
        }
    }

    if (!token) {
        return (
            <div className="verify-page">
                <div className="verify-card">
                    <div className="verify-hex-icon">
                        <i className="fas fa-shield-halved"></i>
                    </div>
                    <h1 className="verify-title">IDENTITY VERIFICATION</h1>
                    <p className="verify-desc">
                        Use the <code>/verify</code> command in Discord to receive your unique verification link.
                        The link will open this page with your personal token.
                    </p>
                    <div className="verify-steps">
                        <div className="verify-step">
                            <span className="verify-step-num">01</span>
                            <span>Type <code>/verify</code> in your Discord server</span>
                        </div>
                        <div className="verify-step">
                            <span className="verify-step-num">02</span>
                            <span>Click the unique link sent by the bot</span>
                        </div>
                        <div className="verify-step">
                            <span className="verify-step-num">03</span>
                            <span>Confirm your identity on this page</span>
                        </div>
                        <div className="verify-step">
                            <span className="verify-step-num">04</span>
                            <span>Get your verified role automatically</span>
                        </div>
                    </div>
                    <Link to="/" className="verify-back">
                        <i className="fas fa-arrow-left"></i> Back to Dashboard
                    </Link>
                </div>
            </div>
        )
    }

    if (loading) {
        return (
            <div className="verify-page">
                <div className="verify-card">
                    <div className="verify-hex-icon spinning">
                        <i className="fas fa-spinner fa-spin"></i>
                    </div>
                    <h1 className="verify-title">VERIFYING TOKEN</h1>
                    <p className="verify-desc">Checking your verification link...</p>
                </div>
            </div>
        )
    }

    if (error) {
        return (
            <div className="verify-page">
                <div className="verify-card">
                    <div className="verify-hex-icon error">
                        <i className="fas fa-exclamation-triangle"></i>
                    </div>
                    <h1 className="verify-title">CONNECTION ERROR</h1>
                    <p className="verify-desc">{error}</p>
                    <Link to="/" className="verify-back">
                        <i className="fas fa-arrow-left"></i> Back to Dashboard
                    </Link>
                </div>
            </div>
        )
    }

    if (data?.status === 'invalid') {
        return (
            <div className="verify-page">
                <div className="verify-card">
                    <div className="verify-hex-icon error">
                        <i className="fas fa-link-slash"></i>
                    </div>
                    <h1 className="verify-title">INVALID TOKEN</h1>
                    <p className="verify-desc">
                        This verification link is not valid or has expired.
                        Please use <code>/verify</code> in Discord to get a new link.
                    </p>
                    <Link to="/" className="verify-back">
                        <i className="fas fa-arrow-left"></i> Back to Dashboard
                    </Link>
                </div>
            </div>
        )
    }

    if (data?.status === 'already_confirmed' || result?.status === 'already_confirmed') {
        return (
            <div className="verify-page">
                <div className="verify-card">
                    <div className="verify-hex-icon success">
                        <i className="fas fa-check-double"></i>
                    </div>
                    <h1 className="verify-title">ALREADY VERIFIED</h1>
                    <p className="verify-desc">
                        <strong>{data?.user_name || result?.user_name}</strong> has already been verified in <strong>{data?.guild_name || result?.guild_name}</strong>.
                    </p>
                    <Link to="/" className="verify-back">
                        <i className="fas fa-arrow-left"></i> Back to Dashboard
                    </Link>
                </div>
            </div>
        )
    }

    if (result?.status === 'verified') {
        return (
            <div className="verify-page">
                <div className="verify-card verified-glow">
                    <div className="verify-hex-icon success">
                        <i className="fas fa-shield-check"></i>
                    </div>
                    <h1 className="verify-title">IDENTITY VERIFIED</h1>
                    <p className="verify-desc">
                        <strong>{result.user_name}</strong> has been verified in <strong>{result.guild_name}</strong>.
                    </p>
                    <div className="verify-result-box">
                        <div className="verify-result-row">
                            <span className="verify-result-label">User</span>
                            <span className="verify-result-value">{result.user_name}</span>
                        </div>
                        <div className="verify-result-row">
                            <span className="verify-result-label">Server</span>
                            <span className="verify-result-value">{result.guild_name}</span>
                        </div>
                        <div className="verify-result-row">
                            <span className="verify-result-label">Role Assigned</span>
                            <span className="verify-result-value highlight">{result.role_name}</span>
                        </div>
                    </div>
                    <div className="verify-scan-line"></div>
                    <p className="verify-footer-text">
                        <i className="fas fa-circle-check"></i> You may now close this page and return to Discord.
                    </p>
                    <Link to="/" className="verify-back">
                        <i className="fas fa-arrow-left"></i> Back to Dashboard
                    </Link>
                </div>
            </div>
        )
    }

    if (result?.status === 'error') {
        return (
            <div className="verify-page">
                <div className="verify-card">
                    <div className="verify-hex-icon error">
                        <i className="fas fa-triangle-exclamation"></i>
                    </div>
                    <h1 className="verify-title">VERIFICATION FAILED</h1>
                    <p className="verify-desc">{result.error || 'An unexpected error occurred.'}</p>
                    <Link to="/" className="verify-back">
                        <i className="fas fa-arrow-left"></i> Back to Dashboard
                    </Link>
                </div>
            </div>
        )
    }

    return (
        <div className="verify-page">
            <div className="verify-card pending-glow">
                <div className="verify-hex-icon pending">
                    <i className="fas fa-fingerprint"></i>
                </div>
                <h1 className="verify-title">CONFIRM IDENTITY</h1>
                <p className="verify-desc">
                    You are about to verify your identity and receive the verified role.
                </p>
                <div className="verify-info-box">
                    {data?.user_avatar && (
                        <img src={data.user_avatar} alt="" className="verify-avatar" />
                    )}
                    <div className="verify-info-rows">
                        <div className="verify-result-row">
                            <span className="verify-result-label">User</span>
                            <span className="verify-result-value">{data?.user_name}</span>
                        </div>
                        <div className="verify-result-row">
                            <span className="verify-result-label">Server</span>
                            <span className="verify-result-value">{data?.guild_name}</span>
                        </div>
                    </div>
                </div>
                <button
                    className="verify-confirm-btn"
                    onClick={handleConfirm}
                    disabled={confirming}
                >
                    {confirming ? (
                        <><i className="fas fa-spinner fa-spin"></i> VERIFYING...</>
                    ) : (
                        <><i className="fas fa-shield-halved"></i> CONFIRM IDENTITY</>
                    )}
                </button>
                <p className="verify-warning">
                    <i className="fas fa-lock"></i> This action is irreversible. Only confirm if this is your account.
                </p>
                <Link to="/" className="verify-back">
                    <i className="fas fa-arrow-left"></i> Cancel
                </Link>
            </div>
        </div>
    )
}
