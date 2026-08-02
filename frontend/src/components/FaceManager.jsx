import React, { useEffect, useState } from 'react'
import axios from 'axios'
import useAuth from '../hooks/useAuth'

const baseUrl = import.meta.env.VITE_API_BASE_URL || 'http://127.0.0.1:8000'

export default function FaceManager(){
  const { token } = useAuth()
  const [faces, setFaces] = useState([])
  const [attendance, setAttendance] = useState([])
  const [name, setName] = useState('')
  const [category, setCategory] = useState('employee')
  const [image, setImage] = useState('')
  const [message, setMessage] = useState('')
  const [saving, setSaving] = useState(false)
  const headers = token ? { Authorization: `Bearer ${token}` } : {}

  const load = async () => {
    try {
      const [faceResult, attendanceResult] = await Promise.all([
        axios.get(`${baseUrl}/faces/`, { headers }),
        axios.get(`${baseUrl}/faces/attendance`, { headers })
      ])
      setFaces(faceResult.data)
      setAttendance(attendanceResult.data)
    } catch {
      setMessage('Could not load face records. Confirm the backend is running.')
    }
  }

  useEffect(() => { if (token) load() }, [token])

  const selectImage = event => {
    const file = event.target.files?.[0]
    if (!file) return
    const reader = new FileReader()
    reader.onload = () => setImage(reader.result)
    reader.readAsDataURL(file)
  }

  const register = async event => {
    event.preventDefault()
    if (!image) return setMessage('Choose a clear photo containing one face.')
    setSaving(true)
    setMessage('')
    try {
      await axios.post(`${baseUrl}/faces/`, { name, category, image_base64: image }, { headers })
      setName(''); setImage(''); event.target.reset()
      setMessage('Face registered successfully.')
      await load()
    } catch (error) {
      setMessage(error.response?.data?.detail || 'Face registration failed.')
    } finally { setSaving(false) }
  }

  const remove = async id => {
    if (!window.confirm('Remove this registered face?')) return
    try { await axios.delete(`${baseUrl}/faces/${id}`, { headers }); await load() }
    catch { setMessage('Could not remove face.') }
  }

  return <div className="bg-white shadow rounded p-4 space-y-5">
    <div className="flex items-center justify-between gap-3"><div><h2 className="text-lg font-medium">Face Recognition</h2><p className="text-sm text-gray-500">Register employees, VIPs, or watchlist persons. Unknown faces create stranger alerts.</p></div><button onClick={load} className="rounded bg-slate-100 px-3 py-2 text-sm">Refresh</button></div>
    {message && <div className="rounded bg-slate-100 p-3 text-sm">{message}</div>}
    <form onSubmit={register} className="grid grid-cols-1 md:grid-cols-4 gap-3 rounded border border-slate-200 p-3">
      <input required value={name} onChange={e => setName(e.target.value)} placeholder="Person name" className="rounded border p-2 text-sm" />
      <select value={category} onChange={e => setCategory(e.target.value)} className="rounded border p-2 text-sm"><option value="employee">Employee</option><option value="vip">VIP</option><option value="watchlist">Watchlist</option></select>
      <input required type="file" accept="image/png,image/jpeg" onChange={selectImage} className="rounded border p-2 text-sm" />
      <button disabled={saving} className="rounded bg-indigo-600 px-3 py-2 text-sm text-white disabled:opacity-50">{saving ? 'Registering…' : 'Register face'}</button>
    </form>
    <div><h3 className="font-medium mb-2">Registered faces</h3>{faces.length === 0 ? <div className="text-sm text-gray-500">No faces registered.</div> : <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-3">{faces.map(face => <div key={face.id} className="rounded border p-3 flex gap-3"><img src={face.image_base64} alt={face.name} className="h-16 w-16 rounded object-cover bg-slate-100" /><div className="min-w-0 flex-1"><div className="font-semibold truncate">{face.name}</div><div className="text-xs text-gray-500 capitalize">{face.category} · {face.recognition_method?.replace('_', ' ')}</div><button onClick={() => remove(face.id)} className="mt-2 text-xs text-red-700">Remove</button></div></div>)}</div>}</div>
    <div><h3 className="font-medium mb-2">Employee attendance</h3>{attendance.length === 0 ? <div className="text-sm text-gray-500">No employee check-ins yet.</div> : <div className="max-h-48 overflow-auto text-sm"><table className="w-full"><thead className="text-left text-xs text-gray-500"><tr><th>Name</th><th>Camera</th><th>Checked in</th></tr></thead><tbody>{attendance.map(entry => <tr key={entry.id} className="border-t"><td className="py-2">{entry.name}</td><td>{entry.camera_id || '—'}</td><td>{new Date(entry.checked_in_at).toLocaleString()}</td></tr>)}</tbody></table></div>}</div>
  </div>
}
