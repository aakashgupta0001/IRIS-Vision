import React, { useEffect, useRef } from 'react'
import { Chart, BarController, BarElement, CategoryScale, LinearScale, Title, Tooltip } from 'chart.js'

Chart.register(BarController, BarElement, CategoryScale, LinearScale, Title, Tooltip)

export default function ObjectsChart({ data }){
  const canvasRef = useRef(null)
  const chartRef = useRef(null)

  useEffect(()=>{
    const ctx = canvasRef.current.getContext('2d')
    if(chartRef.current) chartRef.current.destroy()
    chartRef.current = new Chart(ctx, {
      type: 'bar',
      data: {
        labels: Object.keys(data || {}),
        datasets: [{
          label: 'Count',
          data: Object.values(data || {}),
          backgroundColor: 'rgba(59,130,246,0.6)'
        }]
      },
      options: { responsive: true, maintainAspectRatio: false }
    })
    return ()=> chartRef.current && chartRef.current.destroy()
  },[data])

  return (
    <div className="w-full h-48">
      <canvas ref={canvasRef}></canvas>
    </div>
  )
}
