import { useEffect, useRef, useState } from 'react'
import embed, { type Result } from 'vega-embed'
import type { TopLevelSpec } from 'vega-lite'
import type { PublicationDatum } from '../features/workspace/types'

interface VegaLineChartProps {
  data: PublicationDatum[]
}

export function VegaLineChart({ data }: VegaLineChartProps) {
  const containerRef = useRef<HTMLDivElement>(null)
  const [error, setError] = useState(false)

  useEffect(() => {
    const container = containerRef.current

    if (!container) {
      return
    }

    let result: Result | undefined
    let disposed = false

    const spec: TopLevelSpec = {
      $schema: 'https://vega.github.io/schema/vega-lite/v6.json',
      width: 'container',
      height: 220,
      autosize: { type: 'fit', contains: 'padding' },
      data: { values: data.map((datum) => ({ ...datum })) },
      mark: {
        type: 'line',
        point: { filled: true, size: 72 },
        color: '#376752',
        strokeWidth: 2.5,
      },
      encoding: {
        x: {
          field: 'year',
          type: 'ordinal',
          title: 'Publication year',
          axis: { labelAngle: 0 },
        },
        y: {
          field: 'publicationCount',
          type: 'quantitative',
          title: 'Publications',
          scale: { zero: false },
        },
        tooltip: [
          { field: 'year', type: 'ordinal', title: 'Year' },
          {
            field: 'publicationCount',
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

    void embed(container, spec, {
      actions: false,
      renderer: 'svg',
    })
      .then((embedResult) => {
        if (disposed) {
          embedResult.finalize()
          return
        }

        result = embedResult
      })
      .catch((caughtError: unknown) => {
        console.error('Failed to render the demo chart.', caughtError)

        if (!disposed) {
          setError(true)
        }
      })

    return () => {
      disposed = true
      result?.finalize()
    }
  }, [data])

  if (error) {
    return <p className="chart-error">The demo chart could not be rendered.</p>
  }

  return <div ref={containerRef} className="vega-chart" />
}
