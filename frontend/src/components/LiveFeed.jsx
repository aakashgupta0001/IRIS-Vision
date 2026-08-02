import React, { useCallback, useEffect, useRef, useState } from 'react'
import useAuth from '../hooks/useAuth'
import useSocket from '../hooks/useSocket'

const baseUrl = import.meta.env.VITE_API_BASE_URL || 'http://127.0.0.1:8000'

export default function LiveFeed(){
  const imgRef = useRef(null)
  const [status, setStatus] = useState('disconnected')
  const [fps, setFps] = useState('--')
  const [tracks, setTracks] = useState([])
  const [audioStatus, setAudioStatus] = useState({ available: false, event_type: 'unknown', confidence: 0 })
  const [imageSize, setImageSize] = useState({ width: 0, height: 0 })
  const [cameras, setCameras] = useState([])
  const [selectedCameraId, setSelectedCameraId] = useState(null)
  const [fullScreen, setFullScreen] = useState(false)
  const [zoom, setZoom] = useState(1)
  const [buffer, setBuffer] = useState([])
  const [cameraFrames, setCameraFrames] = useState({})
  const [rawDetections, setRawDetections] = useState([])
  const [quality, setQuality] = useState('medium')
  const [liveTimestamp, setLiveTimestamp] = useState('')
  const [detectionAlerts, setDetectionAlerts] = useState([])
  const [counts, setCounts] = useState({})
  const [entryCounts, setEntryCounts] = useState({})
  const [exitCounts, setExitCounts] = useState({})
  const [cameraError, setCameraError] = useState('')
  const [socketError, setSocketError] = useState('')
  const { token } = useAuth()
  const { socket } = useSocket(token)

  const authHeaders = token ? { Authorization: `Bearer ${token}` } : {}

  // Keep a ref to the latest camera list so async handlers (e.g. addDefaultWebcam)
  // can read current cameras without going stale.
  const camerasRef = useRef(cameras)
  useEffect(() => { camerasRef.current = cameras }, [cameras])

  // Read via ref inside the socket effect below so selecting a camera doesn't
  // tear down and recreate the socket listeners (which was dropping/missing
  // 'detections' events around every camera-selection change).
  const selectedCameraIdRef = useRef(selectedCameraId)
  useEffect(() => { selectedCameraIdRef.current = selectedCameraId }, [selectedCameraId])

  const loadCamerasFromApi = useCallback(async (autoSelect = true) => {
    try {
      const res = await fetch(`${baseUrl}/cameras/`, { headers: authHeaders })
      if (!res.ok) throw new Error('Failed fetching cameras')
      const data = await res.json()
      setCameras(data)
      if (autoSelect && !selectedCameraId && data.length > 0) {
        setSelectedCameraId(data[0].id)
      }
      return data
    } catch (e) {
      console.error('LiveFeed failed to load cameras', e)
      setCameraError('Could not load cameras. Check that the backend is running.')
      return []
    }
  }, [token, selectedCameraId])

  useEffect(()=>{
    if (token) loadCamerasFromApi()
  }, [token, loadCamerasFromApi])

  useEffect(()=>{
    if(!socket) return
    setStatus(socket.connected ? 'connected' : 'connecting')
    socket.on('connect', ()=> { setStatus('connected'); setSocketError('') })
    socket.on('disconnect', reason => { setStatus('disconnected'); setSocketError(reason || 'Connection closed') })
    socket.on('connect_error', error => {
      setStatus('disconnected')
      setSocketError(error?.message || 'Could not connect to the live stream')
    })
    socket.on('camera_fps', data => {
      if (data.camera_id === selectedCameraIdRef.current) setFps(data.fps)
    })
    socket.on('camera_frame', payload => {
      if (!payload) return
      setCameraFrames(prev => ({ ...prev, [payload.camera_id]: payload.b64 }))
      if (payload.camera_id !== selectedCameraIdRef.current) return
      if (payload.b64){
        setLiveTimestamp(new Date(payload.timestamp).toLocaleTimeString())
        setBuffer(prev => [payload.b64, ...prev].slice(0, 10))
      }
    })
    socket.on('detections', d => {
      if(Array.isArray(d.tracks)) setTracks(d.tracks)
      if(Array.isArray(d.raw_detections)) setRawDetections(d.raw_detections)
      setCounts(d.counts || {})
      setEntryCounts(d.entry_count || {})
      setExitCounts(d.exit_count || {})
      if(Array.isArray(d.raw_detections)){
        const alerts = []
        d.raw_detections.forEach(det => {
          if(['weapon','fire','smoke'].includes(det.label)){
            alerts.push({
              label: det.label,
              confidence: det.confidence,
              raw_label: det.raw_label
            })
          }
        })
        setDetectionAlerts(alerts)
      }
    })
    socket.on('audio_status', s => {
      setAudioStatus(s || { available: false, event_type: 'unknown', confidence: 0 })
    })
    return ()=>{
      if(!socket) return
      socket.off('camera_fps')
      socket.off('camera_frame')
      socket.off('detections')
      socket.off('audio_status')
      socket.off('connect_error')
    }
  },[socket])

  // Keep the camera usable if a browser blocks the Socket.IO connection.
  // The backend snapshot route reads from the configured camera directly.
  useEffect(() => {
    if (!selectedCameraId || status === 'connected') return
    let cancelled = false
    let fetching = false
    let consecutiveFailures = 0
    let timer = null

    const loadSnapshot = async () => {
      if (fetching || cancelled) return
      fetching = true
      try {
        const response = await fetch(`${baseUrl}/cameras/${selectedCameraId}/snapshot`, {
          method: 'POST',
          headers: { ...authHeaders }
        })
        if (!response.ok) throw new Error(`Camera returned ${response.status}`)
        const { snapshot } = await response.json()
        if (!snapshot || cancelled) return
        setCameraFrames(previous => ({ ...previous, [selectedCameraId]: snapshot }))
        setBuffer(previous => [snapshot, ...previous].slice(0, 10))
        setLiveTimestamp(new Date().toLocaleTimeString())
        setCameraError('')
        consecutiveFailures = 0

        const detectionResponse = await fetch(`${baseUrl}/last_detection`)
        if (detectionResponse.ok && !cancelled) {
          const { last_detection } = await detectionResponse.json()
          if (last_detection?.camera_id === selectedCameraId) {
            setCounts(last_detection.counts || {})
            setTracks(last_detection.tracks || [])
            setEntryCounts(last_detection.entry_count || {})
            setExitCounts(last_detection.exit_count || {})
          }
        }
      } catch (error) {
        consecutiveFailures++
        if (!cancelled && consecutiveFailures <= 3) {
          setCameraError(`Camera snapshot unavailable (attempt ${consecutiveFailures}): ${error.message}`)
        } else if (!cancelled && consecutiveFailures === 6) {
          setCameraError('Still waiting for camera — check that the backend is streaming.')
        }
      } finally {
        fetching = false
        if (!cancelled) {
          try {
            const base = 1500
            const delay = Math.min(base * Math.pow(2, Math.max(0, consecutiveFailures - 1)), 60000)
            if (timer) window.clearInterval(timer)
            timer = window.setInterval(loadSnapshot, delay)
          } catch(e){}
        }
      }
    }

    loadSnapshot()
    timer = window.setInterval(loadSnapshot, 1500)
    return () => {
      cancelled = true
      window.clearInterval(timer)
    }
  }, [selectedCameraId, status, token])

  const updateImageSize = useCallback(() => {
    if(!imgRef.current) return
    setImageSize({
      width: imgRef.current.clientWidth,
      height: imgRef.current.clientHeight
    })
  }, [])

  useEffect(()=>{
    updateImageSize()
    window.addEventListener('resize', updateImageSize)
    return ()=> window.removeEventListener('resize', updateImageSize)
  }, [updateImageSize])

  const toggleFullScreen = async () => {
    if (!imgRef.current) return
    try {
      if (!document.fullscreenElement) {
        await imgRef.current.requestFullscreen()
        setFullScreen(true)
      } else {
        await document.exitFullscreen()
        setFullScreen(false)
      }
    } catch (error) {
      console.error('Fullscreen toggle failed', error)
    }
  }

  const captureFrame = () => {
    if(!imgRef.current) return
    const canvas = document.createElement('canvas')
    canvas.width = imgRef.current.naturalWidth || imgRef.current.width
    canvas.height = imgRef.current.naturalHeight || imgRef.current.height
    const ctx = canvas.getContext('2d')
    ctx.drawImage(imgRef.current, 0, 0, canvas.width, canvas.height)
    const dataUrl = canvas.toDataURL('image/png')
    const link = document.createElement('a')
    link.href = dataUrl
    link.download = `iris_capture_${Date.now()}.png`
    link.click()
  }

  const changeQuality = async (qualityValue) => {
    setQuality(qualityValue)
    try {
      await fetch(`${baseUrl}/cameras/${selectedCameraId}/quality`, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          ...authHeaders
        },
        body: JSON.stringify({ quality: qualityValue })
      })
    } catch (e) {
      console.error('Failed to change camera quality', e)
    }
  }

  const selectedCamera = cameras.find(cam => cam.id === selectedCameraId)

  const addDefaultWebcam = async () => {
    setCameraError('')
    try {
      const fresh = await loadCamerasFromApi(false)
      const existing = fresh.find(c => String(c.source) === '0')
        || camerasRef.current.find(c => String(c.source) === '0')
      if (existing) {
        setSelectedCameraId(existing.id)
        setCameraError('A webcam (source 0) is already configured — switched to it.')
        return
      }
      const response = await fetch(`${baseUrl}/cameras/`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', ...authHeaders },
        body: JSON.stringify({ name: 'Default Webcam', source: '0', camera_type: 'usb', enabled: true, fps: 10, width: 640, height: 360 })
      })
      if (!response.ok) throw new Error(`Could not add webcam (HTTP ${response.status})`)
      const camera = await response.json()
      setCameras(previous => [...previous, camera])
      setSelectedCameraId(camera.id)
    } catch (error) {
      setCameraError('Could not add the webcam. Use Manage Cameras to add an RTSP/IP source.')
    }
  }

  const currentFrameSrc = selectedCameraId ? cameraFrames[selectedCameraId] : undefined

  const renderTrackBoxes = () => {
    if(!imgRef.current || imageSize.width === 0 || imageSize.height === 0) return null
    const scaledWidth = imgRef.current.naturalWidth || 640
    const scaledHeight = imgRef.current.naturalHeight || 360
    const scaleX = imageSize.width / scaledWidth
    const scaleY = imageSize.height / scaledHeight

    return tracks.map(track => {
      const [x1, y1, x2, y2] = track.bbox || [0,0,0,0]
      const color = {
        person: 'rgba(34,197,94,0.85)',
        car: 'rgba(249,115,22,0.85)',
        bike: 'rgba(59,130,246,0.85)',
        bag: 'rgba(168,85,247,0.85)'
      }[track.label] || 'rgba(56,189,248,0.85)'
      return (
        <React.Fragment key={track.track_id}>
          <div style={{
            position: 'absolute',
            left: `${x1 * scaleX}px`,
            top: `${y1 * scaleY}px`,
            width: `${Math.max(0, (x2 - x1) * scaleX)}px`,
            height: `${Math.max(0, (y2 - y1) * scaleY)}px`,
            border: `2px solid ${color}`,
            boxSizing: 'border-box',
            pointerEvents: 'none'
          }} />
          <div style={{
            position: 'absolute',
            left: `${x1 * scaleX}px`,
            top: `${Math.max(0, y1 * scaleY - 18)}px`,
            background: color,
            color: 'white',
            fontSize: '11px',
            lineHeight: '16px',
            padding: '1px 4px',
            borderRadius: '2px',
            pointerEvents: 'none'
          }}>
            #{track.track_id} {track.label}
          </div>
        </React.Fragment>
      )
    })
  }

  const selectedCameraStatus = selectedCamera ? (status === 'connected' ? 'connected' : 'snapshot mode') : 'no camera selected'

  return (
    <div className="bg-white shadow rounded p-4">
      <div className="flex items-center justify-between mb-3 flex-wrap gap-2">
        <div>
          <h2 className="text-lg font-medium">Live Feed</h2>
          <div className="text-xs text-gray-500">
            {selectedCamera ? selectedCamera.name : 'No camera selected'} • {selectedCameraStatus} • FPS: {fps}
            {liveTimestamp && ` • ${liveTimestamp}`}
          </div>
        </div>
        <div className="flex items-center gap-2 flex-wrap">
          <select
            value={selectedCameraId || ''}
            onChange={e => setSelectedCameraId(e.target.value)}
            className="rounded border-gray-300 text-sm"
          >
            <option value="" disabled>Select camera</option>
            {cameras.map(cam => (
              <option key={cam.id} value={cam.id}>{cam.name}</option>
            ))}
          </select>
          {cameras.length === 0 && (
            <button onClick={addDefaultWebcam} className="rounded bg-indigo-600 text-white px-3 py-1 text-sm">
              Add Default Webcam
            </button>
          )}
          <select value={quality} onChange={e => changeQuality(e.target.value)} className="rounded border-gray-300 text-sm">
            <option value="low">Low</option>
            <option value="medium">Medium</option>
            <option value="high">High</option>
            <option value="native">Native</option>
          </select>
          <button onClick={captureFrame} className="rounded bg-slate-100 px-3 py-1 text-sm">Capture</button>
          <button onClick={toggleFullScreen} className="rounded bg-slate-100 px-3 py-1 text-sm">
            {fullScreen ? 'Exit Fullscreen' : 'Fullscreen'}
          </button>
        </div>
      </div>

      {(cameraError || socketError) && (
        <div className="mb-3 rounded border border-yellow-200 bg-yellow-50 p-2 text-xs text-yellow-800">
          {cameraError || socketError}
        </div>
      )}

      <div className="relative bg-black rounded overflow-hidden flex items-center justify-center" style={{ minHeight: '320px' }}>
        <img
          ref={imgRef}
          src={currentFrameSrc}
          onLoad={updateImageSize}
          alt="Live feed"
          className="w-full h-auto block"
        />
        <div className="absolute inset-0 pointer-events-none">
          {renderTrackBoxes()}
        </div>
      </div>

      <div className="mt-3 grid grid-cols-3 gap-3 text-sm">
        <div>
          <div className="text-xs text-gray-500 uppercase tracking-wide mb-1">Object Counts</div>
          {Object.keys(counts).length === 0 ? (
            <div className="text-gray-400 text-xs">No detections</div>
          ) : (
            <div className="space-y-0.5">
              {Object.entries(counts).map(([label, count]) => (
                <div key={label} className="flex justify-between">
                  <span>{label}</span><span className="font-semibold">{count}</span>
                </div>
              ))}
            </div>
          )}
        </div>
        <div>
          <div className="text-xs text-gray-500 uppercase tracking-wide mb-1">Entries / Exits</div>
          {Object.keys({ ...entryCounts, ...exitCounts }).length === 0 ? (
            <div className="text-gray-400 text-xs">No zone crossings</div>
          ) : (
            <div className="space-y-0.5">
              {Object.keys({ ...entryCounts, ...exitCounts }).map(label => (
                <div key={label} className="flex justify-between">
                  <span>{label}</span>
                  <span>{entryCounts[label] || 0} in / {exitCounts[label] || 0} out</span>
                </div>
              ))}
            </div>
          )}
        </div>
        <div>
          <div className="text-xs text-gray-500 uppercase tracking-wide mb-1">Audio</div>
          <div>{audioStatus.available ? audioStatus.event_type?.replace(/_/g, ' ') : 'unavailable'}</div>
        </div>
      </div>

      {detectionAlerts.length > 0 && (
        <div className="mt-3 rounded border border-red-200 bg-red-50 p-2 text-sm text-red-800">
          <strong>Alert:</strong> {detectionAlerts.map(a => `${a.label} (${Math.round((a.confidence || 0) * 100)}%)`).join(', ')}
        </div>
      )}
    </div>
  )
}

