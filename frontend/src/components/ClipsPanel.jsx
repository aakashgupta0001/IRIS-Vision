import React, { useCallback, useEffect, useRef, useState } from 'react'
import useAuth from '../hooks/useAuth'
import useSocket from '../hooks/useSocket'

const baseUrl = import.meta.env.VITE_API_BASE_URL || 'http://127.0.0.1:8000'

function formatReason(reason){
  return (reason || '').replace(/_/g, ' ')
}

export default function ClipsPanel(){
  const { token } = useAuth()
  const { socket } = useSocket(token)
  const [clips, setClips] = useState([])
  const [message, setMessage] = useState('')
  const [selectedId, setSelectedId] = useState(null)
  const [videoUrl, setVideoUrl] = useState(null)
  const [loadingVideo, setLoadingVideo] = useState(false)
  const objectUrlRef = useRef(null)

  const authHeaders = token ? { Authorization: `Bearer ${token}` } : {}

  const loadClips = useCallback(async () => {
    try {
      const res = await fetch(`${baseUrl}/clips/`, { headers: authHeaders })
      if (!res.ok) throw new Error('Failed to load clips')
      setClips(await res.json())
    } catch (e) {
      setMessage('Could not load clips. Check that the backend is running.')
    }
  }, [token])

  useEffect(() => { if (token) loadClips() }, [token, loadClips])

  useEffect(() => {
    if (!socket) return
    const onClip = () => loadClips()
    socket.on('clip_created', onClip)
    return () => socket.off('clip_created', onClip)
  }, [socket, loadClips])

  useEffect(() => () => {
    if (objectUrlRef.current) URL.revokeObjectURL(objectUrlRef.current)
  }, [])

  const playClip = async (clip) => {
    setSelectedId(clip.id)
    setLoadingVideo(true)
    setMessage('')
    try {
      const res = await fetch(`${baseUrl}/clips/${clip.id}/file`, { headers: authHeaders })
      if (!res.ok) throw new Error('Could not load clip video')
      const blob = await res.blob()
      if (objectUrlRef.current) URL.revokeObjectURL(objectUrlRef.current)
      const url = URL.createObjectURL(blob)
      objectUrlRef.current = url
      setVideoUrl(url)
    } catch (e) {
      setMessage('Could not load clip video.')
      setVideoUrl(null)
    } finally {
      setLoadingVideo(false)
    }
  }

  const deleteClip = async (clipId) => {
    if (!window.confirm('Delete this clip?')) return
    try {
      await fetch(`${baseUrl}/clips/${clipId}`, { method: 'DELETE', headers: authHeaders })
      if (selectedId === clipId) {
        setSelectedId(null)
        setVideoUrl(null)
      }
      await loadClips()
    } catch (e) {
      setMessage('Could not delete clip.')
    }
  }

  return (
    <div className="bg-white shadow rounded p-4">
      <div className="flex items-center justify-between mb-2">
        <h3 className="font-medium">Suspicious Activity Clips</h3>
        <button onClick={loadClips} className="rounded bg-slate-100 px-3 py-1 text-sm">Refresh</button>
      </div>
      <p className="text-xs text-gray-500 mb-3">
        Clips record automatically for cameras with "Enable recording" turned on, when a weapon/fire/smoke
        detection, a watchlist face match, or a high threat score is seen.
      </p>
      {message && <div className="mb-3 rounded border border-red-200 bg-red-50 p-2 text-xs text-red-700">{message}</div>}
      {clips.length === 0 ? (
        <div className="text-sm text-gray-500">No clips recorded yet.</div>
      ) : (
        <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
          <div className="space-y-2 max-h-72 overflow-auto">
            {clips.map(clip => (
              <div
                key={clip.id}
                className={`border rounded p-2 cursor-pointer text-sm ${selectedId === clip.id ? 'border-indigo-400 bg-indigo-50' : 'hover:bg-slate-50'}`}
                onClick={() => playClip(clip)}
              >
                <div className="font-semibold capitalize">{formatReason(clip.reason)}</div>
                <div className="text-xs text-gray-500">Camera: {clip.camera_id || '—'}</div>
                <div className="text-xs text-gray-500">{new Date(clip.created_at).toLocaleString()} • {clip.duration_seconds}s</div>
                <button
                  onClick={(e) => { e.stopPropagation(); deleteClip(clip.id) }}
                  className="mt-1 text-xs text-red-700"
                >
                  Delete
                </button>
              </div>
            ))}
          </div>
          <div className="rounded border border-slate-200 p-2 flex items-center justify-center bg-slate-50 min-h-[10rem]">
            {loadingVideo ? (
              <div className="text-sm text-gray-500">Loading clip…</div>
            ) : videoUrl ? (
              <video src={videoUrl} controls autoPlay className="max-h-64 w-full rounded" />
            ) : (
              <div className="text-sm text-gray-500">Select a clip to play it.</div>
            )}
          </div>
        </div>
      )}
    </div>
  )
}
