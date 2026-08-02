import React, { useState } from 'react'
import axios from 'axios'

const baseUrl = import.meta.env.VITE_API_BASE_URL || 'http://127.0.0.1:8000'

function formatAuthError(error) {
  const data = error?.response?.data
  const detail = data?.detail ?? data?.message ?? error?.message

  // FastAPI validation errors are arrays of objects. Rendering that array in a
  // template produced "[object Object]" instead of the helpful field message.
  if (Array.isArray(detail)) {
    return detail
      .map(item => {
        const field = Array.isArray(item?.loc) ? item.loc.at(-1) : null
        return field ? `${field}: ${item?.msg || 'Invalid value'}` : (item?.msg || 'Invalid request')
      })
      .join('. ')
  }

  if (detail && typeof detail === 'object') {
    return detail.message || JSON.stringify(detail)
  }

  return detail || 'Network error'
}

export default function AuthForm({ mode, onLogin }){
  const [username, setUsername] = useState('')
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [fullName, setFullName] = useState('')
  const [message, setMessage] = useState(null)
  const [loading, setLoading] = useState(false)

  const handleSubmit = async (event) => {
    event.preventDefault()
    setLoading(true)
    setMessage(null)

    try {
      if(mode === 'register'){
        await axios.post(`${baseUrl}/auth/register`, {
          username,
          email,
          password,
          full_name: fullName
        })
        setMessage('Registration successful. You can now log in.')
      } else {
        const formData = new URLSearchParams()
        formData.append('username', username)
        formData.append('password', password)
        const res = await axios.post(`${baseUrl}/auth/login`, formData, {
          headers: { 'Content-Type': 'application/x-www-form-urlencoded' }
        })
        onLogin(res.data.access_token)
      }
    } catch (error) {
      console.error('auth form error', error)
      setMessage(`Error: ${formatAuthError(error)}`)
    } finally {
      setLoading(false)
    }
  }

  return (
    <div className="bg-white rounded shadow p-4 space-y-4">
      <h2 className="text-lg font-semibold">{mode === 'register' ? 'Register' : 'Login'}</h2>
      <form onSubmit={handleSubmit} className="space-y-3">
        <div>
          <label className="block text-sm font-medium text-gray-700">Username</label>
          <input value={username} onChange={e => setUsername(e.target.value)} className="mt-1 block w-full rounded border-gray-300 shadow-sm" required />
        </div>
        {mode === 'register' && (
          <div>
            <label className="block text-sm font-medium text-gray-700">Email</label>
            <input type="email" value={email} onChange={e => setEmail(e.target.value)} className="mt-1 block w-full rounded border-gray-300 shadow-sm" required />
          </div>
        )}
        {mode === 'register' && (
          <div>
            <label className="block text-sm font-medium text-gray-700">Full Name</label>
            <input value={fullName} onChange={e => setFullName(e.target.value)} className="mt-1 block w-full rounded border-gray-300 shadow-sm" />
          </div>
        )}
        <div>
          <label className="block text-sm font-medium text-gray-700">Password</label>
          <input type="password" value={password} onChange={e => setPassword(e.target.value)} className="mt-1 block w-full rounded border-gray-300 shadow-sm" required />
        </div>
        <button type="submit" disabled={loading} className="w-full rounded bg-indigo-600 text-white py-2">
          {loading ? 'Please wait...' : mode === 'register' ? 'Register' : 'Login'}
        </button>
      </form>
      {message && <div className="text-sm text-red-600">{message}</div>}
    </div>
  )
}
