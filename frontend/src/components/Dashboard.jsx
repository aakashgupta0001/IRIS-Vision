import React, { useEffect, useState } from 'react'
import useSocket from '../hooks/useSocket'
import useAuth from '../hooks/useAuth'
import ObjectsChart from './ObjectsChart'
import AudioPanel from './AudioPanel'
import AudioTimeline from './AudioTimeline'
import ClipsPanel from './ClipsPanel'

export default function Dashboard(){
  const { token } = useAuth()
  const { socket } = useSocket(token)
  const [objects, setObjects] = useState({})
  const [faceMatches, setFaceMatches] = useState([])
  const [faceCounts, setFaceCounts] = useState({})
  const [threat, setThreat] = useState('--')
  const [tracks, setTracks] = useState([])
  const [audioStatus, setAudioStatus] = useState({ available: false, event_type: 'unknown' })
  const [fusionStatus, setFusionStatus] = useState({ label: 'normal', score: 0.0, reason: 'No fused state yet.' })
  const [audioHistory, setAudioHistory] = useState([])
  const [alerts, setAlerts] = useState([])

  const audioEventColors = {
    gunshot: 'bg-red-100 text-red-800',
    gunshot_like: 'bg-red-100 text-red-800',
    explosion: 'bg-red-100 text-red-800',
    glass_break: 'bg-fuchsia-100 text-fuchsia-800',
    loud_noise: 'bg-orange-100 text-orange-800',
    scream_like: 'bg-pink-100 text-pink-800',
    shout: 'bg-yellow-100 text-yellow-800',
    alarm_like: 'bg-sky-100 text-sky-800',
    siren_like: 'bg-indigo-100 text-indigo-800',
    silence: 'bg-slate-100 text-slate-800',
    unknown: 'bg-slate-100 text-slate-800'
  }

  useEffect(()=>{
    if(!socket) return
    socket.on('detections', d => {
      // expected d = { counts: { person: 2, car:1 }, threat: 0.2, tracks: [...] }
      if(d.counts) setObjects(d.counts)
      if(d.face_matches) setFaceMatches(d.face_matches)
      if(d.face_counts) setFaceCounts(d.face_counts)
      if(typeof d.threat !== 'undefined') setThreat(d.threat)
      if(Array.isArray(d.tracks)) setTracks(d.tracks)
    })
    socket.on('audio_status', s => {
      setAudioStatus(s)
      if(s && s.time){
        setAudioHistory(prev => [{
          time: s.time,
          rms: s.rms,
          confidence: s.confidence,
          event_type: s.event_type
        }, ...prev].slice(0,20))
      }
    })
    socket.on('fusion_status', f => {
      if(f) setFusionStatus(f)
    })
    socket.on('audio_event', e => {
      setAlerts(prev => [{ time: e.time, message: `${e.event} (${e.confidence})` }, ...prev].slice(0,20))
    })
    socket.on('alert', a => {
      setAlerts(prev => [a, ...prev].slice(0,20))
    })
    return ()=>{
      if(!socket) return
      socket.off('detections')
      socket.off('audio_status')
      socket.off('fusion_status')
      socket.off('audio_event')
      socket.off('alert')
    }
  },[socket])

  return (
    <div className="space-y-4">
      <div className="bg-white shadow rounded p-4">
        <h2 className="text-lg font-medium mb-2">Realtime Analytics</h2>
        <div className="grid grid-cols-3 gap-4">
          <div>
            <div className="text-sm text-gray-500">Threat Score</div>
            <div className="text-2xl font-semibold">{threat}</div>
          </div>
          <div>
            <div className="text-sm text-gray-500">Audio Status</div>
            <div className="text-base">
              {audioStatus.available ? (
                <span className={`inline-flex items-center rounded-full px-2.5 py-1 text-xs font-semibold ${audioEventColors[audioStatus.event_type] ?? audioEventColors.unknown}`}>
                  {audioStatus.event_type?.replace(/_/g, ' ') ?? 'unknown'} • confidence {audioStatus.confidence ?? '--'}
                </span>
              ) : (
                <span className="text-red-500">Audio unavailable</span>
              )}
            </div>
          </div>
          <div>
            <div className="text-sm text-gray-500">Fusion Status</div>
            <div className="text-base">
              <div className="font-semibold">{fusionStatus.label.replace(/_/g, ' ')}</div>
              <div className="text-xs text-gray-500">Score {fusionStatus.score}</div>
              <div className="text-xs text-gray-500 mt-1">{fusionStatus.reason}</div>
            </div>
          </div>
        </div>
      </div>

      <AudioPanel status={audioStatus} />
      <AudioTimeline history={audioHistory} />

      <div className="bg-white shadow rounded p-4">
        <h3 className="font-medium mb-2">Fusion Insight</h3>
        <div className="text-sm text-gray-500 mb-3">Audio and video contributions to the fused alert score.</div>
        <div className="space-y-4">
          <div>
            <div className="flex justify-between text-xs text-gray-500 mb-1">
              <span>Video threat</span>
              <span>{fusionStatus.detection_threat ?? 0.0}</span>
            </div>
            <div className="h-3 bg-slate-200 rounded overflow-hidden">
              <div className="h-full bg-indigo-500" style={{ width: `${Math.min(Math.max((fusionStatus.detection_threat ?? 0) * 100, 0), 100)}%` }} />
            </div>
          </div>
          <div>
            <div className="flex justify-between text-xs text-gray-500 mb-1">
              <span>Audio confidence</span>
              <span>{fusionStatus.audio_confidence ?? 0.0}</span>
            </div>
            <div className="h-3 bg-slate-200 rounded overflow-hidden">
              <div className="h-full bg-emerald-500" style={{ width: `${Math.min(Math.max((fusionStatus.audio_confidence ?? 0) * 100, 0), 100)}%` }} />
            </div>
          </div>
          <div className="rounded border border-slate-200 p-3 bg-slate-50">
            <div className="text-sm font-semibold mb-1">Fusion conclusion</div>
            <div className="text-xs text-gray-600">{fusionStatus.reason}</div>
          </div>
          <div className="rounded border border-slate-200 p-3 bg-slate-50">
            <div className="text-sm font-semibold mb-2">Alert legend</div>
            <div className="grid grid-cols-1 gap-2 text-xs text-gray-600">
              <div><span className="font-semibold">combined_alert</span> — both audio event and video threat are present.</div>
              <div><span className="font-semibold">video_alert</span> — video threat is high, audio is not significant.</div>
              <div><span className="font-semibold">audio_alert</span> — audio event is significant, video threat is low.</div>
              <div><span className="font-semibold">normal</span> — no fused alert condition met.</div>
            </div>
          </div>
        </div>
      </div>

      <div className="bg-white shadow rounded p-4">
        <h3 className="font-medium mb-2">Object Counts</h3>
        <ObjectsChart data={objects} />
      </div>

      <div className="bg-white shadow rounded p-4">
        <h3 className="font-medium mb-2">Face Recognition</h3>
        <div className="grid grid-cols-2 gap-4 mb-4">
          <div>
            <div className="text-xs uppercase tracking-wide text-gray-500">Face counts</div>
            {Object.keys(faceCounts).length === 0 ? (
              <div className="text-xs text-gray-500 mt-2">No face recognition data yet.</div>
            ) : (
              <div className="space-y-1 mt-2 text-sm">
                {Object.entries(faceCounts).map(([label, value]) => (
                  <div key={label} className="flex justify-between">
                    <span>{label}</span>
                    <span className="font-semibold">{value}</span>
                  </div>
                ))}
              </div>
            )}
          </div>
          <div>
            <div className="text-xs uppercase tracking-wide text-gray-500">Latest matches</div>
            {faceMatches.length === 0 ? (
              <div className="text-xs text-gray-500 mt-2">No faces detected.</div>
            ) : (
              <div className="space-y-2 mt-2 text-sm max-h-32 overflow-auto">
                {faceMatches.slice(0, 6).map((face, idx) => (
                  <div key={idx} className="rounded border border-slate-200 p-2 bg-slate-50">
                    <div className="font-semibold">{face.label}</div>
                    <div className="text-xs text-gray-500">Category: {face.category}</div>
                    <div className="text-xs text-gray-500">Confidence: {Math.round((face.confidence || 0) * 100)}%</div>
                  </div>
                ))}
              </div>
            )}
          </div>
        </div>
      </div>

      <div className="bg-white shadow rounded p-4">
        <h3 className="font-medium mb-2">Active Tracks</h3>
        {tracks.length === 0 ? (
          <div className="text-sm text-gray-500">No active tracks</div>
        ) : (
          <div className="space-y-2 max-h-48 overflow-auto text-sm">
            {tracks.map((track)=>(
              <div key={track.track_id} className="border rounded p-2 bg-slate-50">
                <div className="font-semibold">#{track.track_id} {track.label}</div>
                <div>Speed: {track.speed} px/s</div>
                <div>Direction: {track.direction[0].toFixed(1)}, {track.direction[1].toFixed(1)}</div>
                <div>Centroid: {track.centroid.map(v=>v.toFixed(1)).join(', ')}</div>
              </div>
            ))}
          </div>
        )}
      </div>

      <ClipsPanel />

      <div className="bg-white shadow rounded p-4">
        <h3 className="font-medium mb-2">Alerts</h3>
        {alerts.length === 0 ? (
          <div className="text-sm text-gray-500">No alerts</div>
        ) : (
          <ul className="text-sm space-y-1 max-h-48 overflow-auto">
            {alerts.map((a,i)=> (
              <li key={i} className="border-b py-1">{a.time || ''} — {a.message}</li>
            ))}
          </ul>
        )}
      </div>
    </div>
  )
}
