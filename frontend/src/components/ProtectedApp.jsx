import React, { useEffect, useState } from 'react'
import LiveFeed from './LiveFeed'
import Dashboard from './Dashboard'
import CameraManager from './CameraManager'
import FaceManager from './FaceManager'
import useAuth from '../hooks/useAuth'

const baseUrl = import.meta.env.VITE_API_BASE_URL || 'http://127.0.0.1:8000'

export default function ProtectedApp({ onLogout }){
  const [showCameraManager, setShowCameraManager] = useState(false)
  const [showFaceManager, setShowFaceManager] = useState(false)
  const { token } = useAuth()
  const [anonymousMode, setAnonymousMode] = useState(false)

  useEffect(() => {
    // If a token exists, verify it; otherwise fall through to anonymous detection below
    if (token) {
      fetch(`${baseUrl}/auth/users/me`, { headers: { Authorization: `Bearer ${token}` } })
        .then(response => { if (!response.ok) onLogout() })
        .catch(() => onLogout())
    }

    // Detect whether the backend is running in anonymous mode by querying the
    // users/me endpoint without authorization. When DISABLE_AUTH=1 the backend
    // returns an anonymous user object.
    let cancelled = false
    fetch(`${baseUrl}/auth/users/me`).then(async res => {
      if (cancelled) return
      if (!res.ok) return
      try {
        const data = await res.json()
        if (data && data.username === 'anonymous') setAnonymousMode(true)
      } catch (e) {
        // ignore parse errors
      }
    }).catch(()=>{})

    return () => { cancelled = true }
  }, [token, onLogout])

  return (
    <div className="min-h-screen bg-gray-100 text-gray-900">
      <header className="p-4 bg-white shadow flex justify-between items-center">
        <div>
          <h1 className="text-xl font-semibold">IRIS Vision</h1>
          <p className="text-sm text-gray-500">Secure surveillance dashboard</p>
          {anonymousMode && <div className="mt-1 text-xs text-yellow-700">Running in anonymous dev mode (auth disabled)</div>}
        </div>
        <div className="flex items-center gap-2">
          <button onClick={() => setShowCameraManager(prev => !prev)} className="rounded bg-indigo-600 text-white px-3 py-2">{showCameraManager ? 'Hide' : 'Manage Cameras'}</button>
          <button onClick={() => setShowFaceManager(prev => !prev)} className="rounded bg-violet-600 text-white px-3 py-2">{showFaceManager ? 'Hide' : 'Manage Faces'}</button>
          {!anonymousMode && <button onClick={onLogout} className="rounded bg-red-600 text-white px-3 py-2">Logout</button>}
        </div>
      </header>
      <main className="p-4 grid grid-cols-3 gap-4">
        <section className="col-span-2">
          <LiveFeed />
          {showCameraManager && <div className="mt-4"><CameraManager /></div>}
          {showFaceManager && <div className="mt-4"><FaceManager /></div>}
        </section>
        <aside>
          <Dashboard />
        </aside>
      </main>
    </div>
  )
}
