import React, { useEffect, useState } from 'react'
import axios from 'axios'
import useAuth from '../hooks/useAuth'

const baseUrl = import.meta.env.VITE_API_BASE_URL || 'http://127.0.0.1:8000'

const emptyCamera = {
  name: '',
  source: '',
  camera_type: 'rtsp',
  enabled: true,
  fps: 10,
  width: 640,
  height: 360,
  recording_enabled: false,
  description: ''
}

export default function CameraManager(){
  const { token } = useAuth()
  const [cameras, setCameras] = useState([])
  const [selected, setSelected] = useState(null)
  const [cameraForm, setCameraForm] = useState(emptyCamera)
  const [message, setMessage] = useState(null)
  const [loading, setLoading] = useState(false)

  const authHeaders = token ? { Authorization: `Bearer ${token}` } : {}

  const loadCameras = async () => {
    try {
      const res = await axios.get(`${baseUrl}/cameras`, { headers: authHeaders })
      setCameras(res.data)
    } catch (error) {
      setMessage('Error loading cameras')
    }
  }

  useEffect(()=>{
    loadCameras()
  }, [])

  const selectCamera = (camera) => {
    setSelected(camera)
    setCameraForm({
      name: camera.name,
      source: camera.source,
      camera_type: camera.camera_type,
      enabled: camera.enabled,
      fps: camera.fps,
      width: camera.width,
      height: camera.height,
      recording_enabled: camera.recording_enabled,
      description: camera.description || ''
    })
    setMessage(null)
  }

  const resetForm = () => {
    setSelected(null)
    setCameraForm(emptyCamera)
    setMessage(null)
  }

  const saveCamera = async (event) => {
    event.preventDefault()
    setLoading(true)
    setMessage(null)
    try {
      const payload = { ...cameraForm }
      if(selected){
        await axios.put(`${baseUrl}/cameras/${selected.id}`, payload, { headers: authHeaders })
        setMessage('Camera updated successfully.')
      } else {
        await axios.post(`${baseUrl}/cameras`, payload, { headers: authHeaders })
        setMessage('Camera added successfully.')
      }
      await loadCameras()
      resetForm()
    } catch (error) {
      setMessage(error?.response?.data?.detail || 'Failed to save camera.')
    } finally {
      setLoading(false)
    }
  }

  const deleteCamera = async (cameraId) => {
    try {
      await axios.delete(`${baseUrl}/cameras/${cameraId}`, { headers: authHeaders })
      setMessage('Camera deleted.')
      await loadCameras()
      resetForm()
    } catch (error) {
      setMessage('Failed to delete camera.')
    }
  }

  const toggleEnabled = async (camera) => {
    try {
      await axios.post(`${baseUrl}/cameras/${camera.id}/${camera.enabled ? 'disable' : 'enable'}`, {}, { headers: authHeaders })
      setMessage(`Camera ${camera.enabled ? 'disabled' : 'enabled'}.`)
      await loadCameras()
      resetForm()
    } catch (error) {
      setMessage('Failed to update camera state.')
    }
  }

  const probeCamera = async (cameraId) => {
    try {
      const res = await axios.get(`${baseUrl}/cameras/${cameraId}?probe=true`, { headers: authHeaders })
      const updated = res.data
      setMessage(`Probe result: ${updated.status}, ${updated.actual_fps ?? '--'} FPS @ ${updated.actual_resolution?.width ?? '--'}x${updated.actual_resolution?.height ?? '--'}`)
      await loadCameras()
    } catch (error) {
      setMessage('Probe failed.')
    }
  }

  return (
    <div className="bg-white shadow rounded p-4 space-y-4">
      <div className="flex items-center justify-between">
        <h2 className="text-lg font-semibold">Camera Management</h2>
      </div>
      {message && <div className="rounded border border-red-200 bg-red-50 p-3 text-sm text-red-700">{message}</div>}
      <div className="grid grid-cols-2 gap-4">
        <div className="space-y-3">
          <div className="rounded border border-slate-200 p-3 space-y-3">
            <div className="text-sm font-semibold">Camera List</div>
            {cameras.length === 0 ? (
              <div className="text-sm text-gray-500">No cameras configured.</div>
            ) : (
              <div className="space-y-2 max-h-72 overflow-auto">
                {cameras.map((camera)=>(
                  <div key={camera.id} className="border rounded p-3 hover:bg-slate-50 cursor-pointer" onClick={()=>selectCamera(camera)}>
                    <div className="font-semibold">{camera.name}</div>
                    <div className="text-xs text-gray-500">{camera.camera_type.toUpperCase()} • {camera.enabled ? 'Enabled' : 'Disabled'}</div>
                    <div className="text-xs text-gray-500">{camera.source}</div>
                  </div>
                ))}
              </div>
            )}
          </div>
          <div className="rounded border border-slate-200 p-3 space-y-2">
            <div className="text-sm font-semibold">Quick Actions</div>
            {cameras.map((camera)=>(
              <div key={camera.id} className="flex items-center justify-between gap-2 text-xs">
                <span>{camera.name}</span>
                <div className="flex gap-2">
                  <button onClick={()=>probeCamera(camera.id)} className="rounded bg-slate-100 px-2 py-1">Probe</button>
                  <button onClick={()=>toggleEnabled(camera)} className="rounded bg-slate-100 px-2 py-1">{camera.enabled ? 'Disable' : 'Enable'}</button>
                </div>
              </div>
            ))}
          </div>
        </div>
        <div className="rounded border border-slate-200 p-4">
          <form onSubmit={saveCamera} className="space-y-3">
            <div className="text-sm font-semibold">{selected ? 'Edit Camera' : 'Add Camera'}</div>
            <div>
              <label className="block text-sm font-medium text-gray-700">Name</label>
              <input value={cameraForm.name} onChange={e => setCameraForm({...cameraForm, name: e.target.value})} className="mt-1 block w-full rounded border-gray-300 shadow-sm" required />
            </div>
            <div>
              <label className="block text-sm font-medium text-gray-700">Source</label>
              <input value={cameraForm.source} onChange={e => setCameraForm({...cameraForm, source: e.target.value})} className="mt-1 block w-full rounded border-gray-300 shadow-sm" required />
            </div>
            <div className="grid grid-cols-2 gap-3">
              <div>
                <label className="block text-sm font-medium text-gray-700">Type</label>
                <select value={cameraForm.camera_type} onChange={e => setCameraForm({...cameraForm, camera_type: e.target.value})} className="mt-1 block w-full rounded border-gray-300 shadow-sm">
                  <option value="rtsp">RTSP</option>
                  <option value="usb">USB</option>
                  <option value="ip">IP</option>
                </select>
              </div>
              <div>
                <label className="block text-sm font-medium text-gray-700">Enabled</label>
                <select value={String(cameraForm.enabled)} onChange={e => setCameraForm({...cameraForm, enabled: e.target.value === 'true'})} className="mt-1 block w-full rounded border-gray-300 shadow-sm">
                  <option value="true">Yes</option>
                  <option value="false">No</option>
                </select>
              </div>
            </div>
            <div className="grid grid-cols-3 gap-3">
              <div>
                <label className="block text-sm font-medium text-gray-700">FPS</label>
                <input type="number" value={cameraForm.fps} onChange={e => setCameraForm({...cameraForm, fps: Number(e.target.value)})} className="mt-1 block w-full rounded border-gray-300 shadow-sm" />
              </div>
              <div>
                <label className="block text-sm font-medium text-gray-700">Width</label>
                <input type="number" value={cameraForm.width} onChange={e => setCameraForm({...cameraForm, width: Number(e.target.value)})} className="mt-1 block w-full rounded border-gray-300 shadow-sm" />
              </div>
              <div>
                <label className="block text-sm font-medium text-gray-700">Height</label>
                <input type="number" value={cameraForm.height} onChange={e => setCameraForm({...cameraForm, height: Number(e.target.value)})} className="mt-1 block w-full rounded border-gray-300 shadow-sm" />
              </div>
            </div>
            <div className="flex items-center gap-2">
              <input id="recording_enabled" type="checkbox" checked={cameraForm.recording_enabled} onChange={e => setCameraForm({...cameraForm, recording_enabled: e.target.checked})} className="h-4 w-4 rounded border-gray-300 text-indigo-600" />
              <label htmlFor="recording_enabled" className="text-sm text-gray-700">Enable recording</label>
            </div>
            <div>
              <label className="block text-sm font-medium text-gray-700">Description</label>
              <textarea value={cameraForm.description} onChange={e => setCameraForm({...cameraForm, description: e.target.value})} className="mt-1 block w-full rounded border-gray-300 shadow-sm" rows="3" />
            </div>
            <div className="flex gap-2">
              <button type="submit" disabled={loading} className="rounded bg-indigo-600 text-white px-4 py-2">{selected ? 'Update' : 'Add'} Camera</button>
              <button type="button" onClick={resetForm} className="rounded bg-slate-100 px-4 py-2">Reset</button>
              {selected && <button type="button" onClick={()=>deleteCamera(selected.id)} className="rounded bg-red-600 text-white px-4 py-2">Delete</button>}
            </div>
          </form>
        </div>
      </div>
    </div>
  )
}
