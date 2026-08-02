import React, { createContext, useContext, useEffect, useState, useRef } from 'react'

const AUTH_TOKEN_KEY = 'iris_vision_token'

function parseTokenExpiry(t) {
  try {
    const parts = t.split('.')
    if (parts.length < 2) return null
    const payload = JSON.parse(atob(parts[1].replace(/-/g, '+').replace(/_/g, '/')))
    if (!payload || !payload.exp) return null
    // return milliseconds
    return payload.exp * 1000
  } catch (e) {
    return null
  }
}

const AuthContext = createContext(null)

export function AuthProvider({ children }){
  const [token, setToken] = useState(() => localStorage.getItem(AUTH_TOKEN_KEY) || null)
  const [expiresAt, setExpiresAt] = useState(() => token ? parseTokenExpiry(token) : null)
  const logoutTimerRef = useRef(null)

  useEffect(()=>{
    if(token){
      localStorage.setItem(AUTH_TOKEN_KEY, token)
      const exp = parseTokenExpiry(token)
      setExpiresAt(exp)

      if (logoutTimerRef.current) {
        clearTimeout(logoutTimerRef.current)
        logoutTimerRef.current = null
      }

      if (exp) {
        const now = Date.now()
        const msUntilExp = Math.max(0, exp - now)
        // Auto-logout when token expires. If already expired, logout immediately.
        logoutTimerRef.current = setTimeout(() => {
          setToken(null)
        }, msUntilExp)
      }
    } else {
      localStorage.removeItem(AUTH_TOKEN_KEY)
      setExpiresAt(null)
      if (logoutTimerRef.current) {
        clearTimeout(logoutTimerRef.current)
        logoutTimerRef.current = null
      }
    }

    return () => {
      if (logoutTimerRef.current) {
        clearTimeout(logoutTimerRef.current)
        logoutTimerRef.current = null
      }
    }
  },[token])

  const login = (newToken) => setToken(newToken)
  const logout = () => setToken(null)
  const isExpired = !!expiresAt && Date.now() >= expiresAt

  return (
    <AuthContext.Provider value={{ token, login, logout, expiresAt, isExpired }}>
      {children}
    </AuthContext.Provider>
  )
}

export default function useAuth(){
  const ctx = useContext(AuthContext)
  if (!ctx) {
    throw new Error('useAuth must be used within an AuthProvider')
  }
  return ctx
}
