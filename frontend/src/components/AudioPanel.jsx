import React from 'react'

export default function AudioPanel({ status }){
  const available = status?.available
  const eventType = status?.event_type || 'unknown'
  const confidence = typeof status?.confidence !== 'undefined' ? status.confidence : '--'
  const rms = typeof status?.rms !== 'undefined' ? status.rms : '--'
  const centroid = typeof status?.centroid !== 'undefined' ? status.centroid : '--'

  const statusColor = available ? 'text-green-600' : 'text-red-600'
  const eventLabel = available ? eventType.replace('_', ' ') : 'No audio'
  const weaponType = status?.weapon_type

  const legendItems = [
    { label: 'Dataset firearm class', color: 'bg-red-500' },
    { label: 'explosion', color: 'bg-red-700' },
    { label: 'glass_break', color: 'bg-fuchsia-500' },
    { label: 'scream_like / shout', color: 'bg-pink-500' },
    { label: 'alarm_like', color: 'bg-sky-500' },
    { label: 'siren_like', color: 'bg-indigo-500' },
    { label: 'loud_noise / unknown sound', color: 'bg-orange-500' },
    { label: 'silence', color: 'bg-slate-400' }
  ]

  return (
    <div className="bg-white shadow rounded p-4">
      <div className="flex items-center justify-between mb-2">
        <h3 className="text-lg font-medium">Audio Monitoring</h3>
        <span className={`text-sm font-semibold ${statusColor}`}>{available ? 'Live' : 'Offline'}</span>
      </div>
      <div className="grid grid-cols-2 gap-3 text-sm">
        <div className="space-y-1">
          <div className="text-gray-500">Detected Event</div>
          <div className="font-semibold">{eventLabel}</div>
          {weaponType && <div className="text-xs text-gray-500">Candidate: {weaponType}</div>}
        </div>
        <div className="space-y-1">
          <div className="text-gray-500">Confidence</div>
          <div className="font-semibold">{confidence}</div>
        </div>
        <div className="space-y-1">
          <div className="text-gray-500">RMS</div>
          <div className="font-semibold">{rms}</div>
        </div>
        <div className="space-y-1">
          <div className="text-gray-500">Centroid</div>
          <div className="font-semibold">{centroid}</div>
        </div>
      </div>
      {available && (
        <div className="mt-4">
          <div className="text-gray-500 text-xs uppercase tracking-wide mb-1">Signal Strength</div>
          <div className="h-3 bg-slate-200 rounded-full overflow-hidden">
            <div className="h-full bg-teal-500 rounded-full" style={{ width: `${Math.min(Math.max(rms * 100, 0), 100)}%` }} />
          </div>
        </div>
      )}
      <div className="mt-4">
        <div className="text-gray-500 text-xs uppercase tracking-wide mb-2">Classification</div>
        <div className="grid grid-cols-1 gap-2 text-xs">
          {legendItems.map(item => (
            <div key={item.label} className="flex items-center gap-2">
              <span className={`w-3 h-3 rounded-full ${item.color}`} />
              <span>{item.label}</span>
            </div>
          ))}
        </div>
      </div>
    </div>
  )
}
