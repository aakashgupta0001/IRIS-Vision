import { useEffect, useState } from 'react'
import { io } from 'socket.io-client'

let socketInstance = null
let socketToken = null
let socketRefCount = 0

export default function useSocket(token){
  const [socket, setSocket] = useState(null)

  useEffect(()=>{
    // If token present, check expiry; if expired, clean up and avoid creating socket.
    const isTokenExpired = (t) => {
      try {
        const parts = t.split('.')
        if (parts.length < 2) return false
        // base64url -> base64
        const payload = JSON.parse(atob(parts[1].replace(/-/g, '+').replace(/_/g, '/')))
        return payload.exp && payload.exp < Math.floor(Date.now() / 1000)
      } catch (e) {
        return false
      }
    }

    if (token && isTokenExpired(token)) {
      if (socketInstance) {
        socketRefCount = 0
        socketInstance.close()
        socketInstance = null
        socketToken = null
      }
      setSocket(null)
      return
    }

    if(socketInstance && socketToken !== token){
      socketInstance.close()
      socketInstance = null
      socketToken = null
      socketRefCount = 0
    }

    if(!socketInstance){
      const base = import.meta.env.VITE_API_BASE_URL || 'http://127.0.0.1:8000'
      const auth = token ? { token } : undefined
      socketInstance = io(base, {
        auth,
        autoConnect: true,
        // Polling works consistently for local development even when a browser
        // or security product blocks the WebSocket upgrade on localhost.
        transports: ['polling'],
        upgrade: false,
        reconnection: true,
        reconnectionAttempts: Infinity,
        reconnectionDelay: 1000,
        reconnectionDelayMax: 30000
      })
      socketToken = token
      socketInstance.on('connect', () => console.debug('socket connected', socketInstance.id, 'transport=', socketInstance.io?.transport?.name))
      socketInstance.on('connect_error', (err) => {
        console.error('socket connect_error', err)
        // If authentication failed, stop reconnecting — the token must be refreshed.
        if (err && err.message && /auth/i.test(err.message)) {
          try {
            socketInstance.close()
          } catch(e){}
          socketInstance = null
          socketToken = null
          socketRefCount = 0
          setSocket(null)
        }
      })
      socketInstance.on('connect_timeout', (err) => console.error('socket connect_timeout', err))
      socketInstance.on('reconnect_attempt', (n) => console.warn('socket reconnect_attempt', n))
    }

    socketRefCount += 1
    setSocket(socketInstance)

    return () => {
      socketRefCount = Math.max(socketRefCount - 1, 0)
      if(socketRefCount === 0 && socketInstance){
        socketInstance.close()
        socketInstance = null
        socketToken = null
      }
    }
  },[token])

  return { socket }
}
