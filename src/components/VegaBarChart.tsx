import { useEffect, useRef, useState } from 'react'
import embed, { type Result } from 'vega-embed'
import type { TopLevelSpec } from 'vega-lite'
import type { CategoryDatum } from '../features/workspace/types'

export function VegaBarChart({ data }: { data: CategoryDatum[] }) {
  const containerRef = useRef<HTMLDivElement>(null)
  const [error, setError] = useState(false)

  useEffect(() => {
    const container = containerRef.current
    if (!container) return
    let result: Result | undefined
    let disposed = false
    const spec: TopLevelSpec = {
      $schema: 'https://vega.github.io/schema/vega-lite/v6.json',
      width: 'container',
      height: 280,
      autosize: { type: 'fit', contains: 'padding' },
      data: { values: data.map((datum) => ({ ...datum })) },
      mark: { type: 'bar', color: '#47745f', cornerRadiusEnd: 3 },
      encoding: {
        y: {
          field: 'label',
          type: 'nominal',
          title: null,
          sort: '-x',
          axis: { labelLimit: 180 },
        },
        x: {
          field: 'value',
          type: 'quantitative',
          title: 'Distinct publications',
        },
        tooltip: [
          { field: 'label', type: 'nominal', title: 'Name' },
          {
            field: 'value',
            type: 'quantitative',
            title: 'Publications',
            format: ',d',
          },
        ],
      },
      config: {
        background: '#ffffff',
        view: { stroke: null },
        axis: {
          domainColor: '#b9bfba',
          gridColor: '#e8ebe8',
          labelColor: '#59615b',
          titleColor: '#353d37',
          titleFontWeight: 600,
        },
      },
    }

    setError(false)
    void embed(container, spec, { actions: false, renderer: 'svg' })
      .then((embedResult) => {
        if (disposed) embedResult.finalize()
        else result = embedResult
      })
      .catch((caughtError: unknown) => {
        console.error('Failed to render the bar chart.', caughtError)
        if (!disposed) setError(true)
      })

    return () => {
      disposed = true
      result?.finalize()
    }
  }, [data])

  if (error) return <p className="chart-error">The chart could not be rendered.</p>
  return <div ref={containerRef} className="vega-chart" />
}
