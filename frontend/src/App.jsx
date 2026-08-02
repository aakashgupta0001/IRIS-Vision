import React, { useEffect, useState } from 'react'
import useAuth from './hooks/useAuth'
import ProtectedApp from './components/ProtectedApp'
import AuthForm from './components/AuthForm'

const baseUrl = import.meta.env.VITE_API_BASE_URL || 'http://127.0.0.1:8000'

export default function App(){
  const { token, login, logout } = useAuth()
  const [mode, setMode] = useState('login')
  const [checkingAnonymous, setCheckingAnonymous] = useState(true)

  useEffect(() => {
    if (token) { setCheckingAnonymous(false); return }
    let cancelled = false
    // If the backend is running with DISABLE_AUTH=1, /auth/users/me responds
    // with an anonymous user even without a token. Detect that and obtain an
    // anonymous session automatically so dev users aren't stuck at a login
    // form the backend doesn't actually require.
    fetch(`${baseUrl}/auth/users/me`)
      .then(async res => {
        if (!res.ok) return null
        const data = await res.json()
        return data?.username === 'anonymous' ? data : null
      })
      .then(async anon => {
        if (cancelled || !anon) return
        const formData = new URLSearchParams()
        formData.append('username', 'anonymous')
        formData.append('password', 'anonymous')
        const res = await fetch(`${baseUrl}/auth/login`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/x-www-form-urlencoded' },
          body: formData
        })
        if (!res.ok || cancelled) return
        const data = await res.json()
        login(data.access_token)
      })
      .catch(() => {})
      .finally(() => { if (!cancelled) setCheckingAnonymous(false) })
    return () => { cancelled = true }
  }, [token])

  if (!token) {
    if (checkingAnonymous) {
      return <div className="min-h-screen bg-gray-100 flex items-center justify-center text-gray-500">Connecting…</div>
    }
    return (
      <div className="min-h-screen bg-gray-100 flex items-center justify-center p-4">
        <div className="w-full max-w-sm space-y-4">
          <div className="text-center">
            <h1 className="text-2xl font-semibold text-gray-900">IRIS Vision</h1>
            <p className="text-sm text-gray-500">Secure surveillance dashboard</p>
          </div>
          <AuthForm mode={mode} onLogin={login} />
          <button
            type="button"
            onClick={() => setMode(mode === 'login' ? 'register' : 'login')}
            className="w-full text-center text-sm text-indigo-600 hover:underline"
          >
            {mode === 'login' ? 'Need an account? Register' : 'Already have an account? Log in'}
          </button>
        </div>
      </div>
    )
  }

  return <ProtectedApp onLogout={logout} />
}
