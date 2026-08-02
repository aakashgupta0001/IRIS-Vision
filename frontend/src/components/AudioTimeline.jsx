import React, { useEffect, useRef } from 'react'
import { Chart, LineController, LineElement, PointElement, CategoryScale, LinearScale, Title, Tooltip, Legend, Filler } from 'chart.js'

Chart.register(LineController, LineElement, PointElement, CategoryScale, LinearScale, Title, Tooltip, Legend, Filler)

export default function AudioTimeline({ history }){
  const canvasRef = useRef(null)
  const chartRef = useRef(null)

  useEffect(()=>{
    const ctx = canvasRef.current?.getContext('2d')
    if(!ctx) return

    const labels = history.map(item => item.time ? item.time.split('T')[1].split('.')[0] : '')
    const rmsData = history.map(item => item.rms ?? 0)
    const confidenceData = history.map(item => item.confidence ?? 0)

    if(chartRef.current) chartRef.current.destroy()
    chartRef.current = new Chart(ctx, {
      type: 'line',
      data: {
        labels,
        datasets: [
          {
            label: 'RMS',
            data: rmsData,
            borderColor: 'rgba(34,197,94,0.85)',
            backgroundColor: 'rgba(34,197,94,0.2)',
            tension: 0.4,
            fill: true,
            yAxisID: 'y-rms'
          },
          {
            label: 'Confidence',
            data: confidenceData,
            borderColor: 'rgba(59,130,246,0.85)',
            backgroundColor: 'rgba(59,130,246,0.2)',
            tension: 0.4,
            fill: true,
            yAxisID: 'y-confidence'
          }
        ]
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        plugins: {
          legend: { position: 'bottom' },
          tooltip: { mode: 'index', intersect: false }
        },
        scales: {
          x: { display: true, title: { display: false } },
          'y-rms': { display: true, position: 'left', title: { display: true, text: 'RMS' }, min: 0 },
          'y-confidence': { display: true, position: 'right', title: { display: true, text: 'Confidence' }, min: 0, max: 1, grid: { drawOnChartArea: false } }
        }
      }
    })

    return ()=> chartRef.current && chartRef.current.destroy()
  }, [history])

  const legendItems = [
    { label: 'gunshot_like', color: 'bg-red-500' },
    { label: 'explosion', color: 'bg-red-700' },
    { label: 'glass_break', color: 'bg-fuchsia-500' },
    { label: 'loud_noise', color: 'bg-orange-500' },
    { label: 'scream_like', color: 'bg-pink-500' },
    { label: 'shout', color: 'bg-yellow-500' },
    { label: 'alarm_like', color: 'bg-sky-500' },
    { label: 'siren_like', color: 'bg-indigo-500' },
    { label: 'silence', color: 'bg-slate-400' }
  ]

  return (
    <div className="bg-white shadow rounded p-4">
      <div className="flex items-center justify-between mb-2">
        <h3 className="text-lg font-medium">Audio History</h3>
        <div className="text-xs text-gray-500">Latest {history.length} samples</div>
      </div>
      <div className="w-full h-56">
        <canvas ref={canvasRef} />
      </div>
      <div className="mt-4">
        <div className="text-gray-500 text-xs uppercase tracking-wide mb-2">Audio event legend</div>
        <div className="grid grid-cols-2 gap-2 text-xs">
          {legendItems.map(item => (
            <div key={item.label} className="flex items-center gap-2">
              <span className={`w-3 h-3 rounded-full ${item.color}`} />
              <span>{item.label.replace(/_/g, ' ')}</span>
            </div>
          ))}
        </div>
      </div>
    </div>
  )
}
