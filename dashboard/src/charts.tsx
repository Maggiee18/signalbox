import type { ReactNode } from 'react'
import { Bar, BarChart, CartesianGrid, Legend, Line, LineChart, Rectangle, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import type { Day } from './api'
import { count, day, money, speed } from './words'

const AXIS = { tick: { fill: 'var(--quiet)', fontSize: 12 }, stroke: 'var(--line)', tickLine: false }
const GAP = { stroke: 'var(--surface)', strokeWidth: 2 }

function Figure({ title, children }: { title: string; children: ReactNode }) {
  return (
    <figure>
      <figcaption>{title}</figcaption>
      <div className="plot">{children}</div>
    </figure>
  )
}

const parts = (format: (n: number) => string, width: number) => [
  <CartesianGrid key="grid" vertical={false} stroke="var(--line)" />,
  <XAxis key="x" dataKey="day" tickFormatter={day} minTickGap={28} {...AXIS} />,
  <YAxis key="y" width={width} tickFormatter={format} allowDecimals={format !== count} {...AXIS} axisLine={false} />,
  <Tooltip key="tip" isAnimationActive={false} cursor={{ fill: 'var(--hover)', stroke: 'var(--line)' }}
    contentStyle={{ background: 'var(--surface)', border: '1px solid var(--line)', borderRadius: 6 }}
    itemStyle={{ color: 'var(--ink)' }} labelStyle={{ color: 'var(--quiet)' }}
    labelFormatter={(value) => day(String(value))} formatter={(value) => format(Number(value))} />,
]
const legend = <Legend key="legend" align="left" verticalAlign="top" height={30} iconSize={10} itemSorter={null}
  formatter={(name) => <span className="legend">{name}</span>} />

export function CallsChart({ days }: { days: Day[] }) {
  const rows = days.map((d) => ({ day: d.day, Answered: d.calls - d.errors, Failed: d.errors }))
  return (
    <Figure title="Calls each day">
      <ResponsiveContainer>
        <BarChart data={rows} maxBarSize={24}>
          {parts(count, 44)}{legend}
          <Bar dataKey="Answered" stackId="calls" fill="var(--blue)" isAnimationActive={false} {...GAP}
            shape={(p: any) => <Rectangle {...p} radius={p.payload.Failed ? 0 : [4, 4, 0, 0]} />} />
          <Bar dataKey="Failed" stackId="calls" fill="var(--red)" isAnimationActive={false} radius={[4, 4, 0, 0]} {...GAP} />
        </BarChart>
      </ResponsiveContainer>
    </Figure>
  )
}

export function CostChart({ days }: { days: Day[] }) {
  const rows = days.map((d) => ({ day: d.day, Cost: d.cost_usd }))
  return (
    <Figure title="Cost each day, estimated at list price">
      <ResponsiveContainer>
        <BarChart data={rows} maxBarSize={24}>
          {parts(money, 64)}
          <Bar dataKey="Cost" fill="var(--blue)" isAnimationActive={false} radius={[4, 4, 0, 0]} />
        </BarChart>
      </ResponsiveContainer>
    </Figure>
  )
}

export function SpeedChart({ days }: { days: Day[] }) {
  const rows = days.map((d) => ({ day: d.day, Typical: d.typical_ms, 'Slowest 5%': d.slowest_5_ms }))
  const line = { strokeWidth: 2, isAnimationActive: false, activeDot: { r: 5 } }
  return (
    <Figure title="Time for a call">
      <ResponsiveContainer>
        <LineChart data={rows}>
          {parts(speed, 60)}{legend}
          <Line dataKey="Typical" stroke="var(--blue)" dot={{ r: 4, fill: 'var(--blue)', ...GAP }} {...line} />
          <Line dataKey="Slowest 5%" stroke="var(--orange)" dot={{ r: 4, fill: 'var(--orange)', ...GAP }} {...line} />
        </LineChart>
      </ResponsiveContainer>
    </Figure>
  )
}
