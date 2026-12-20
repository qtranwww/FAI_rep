import { useEffect, useRef, useState } from 'react'
import embed, { type Result } from 'vega-embed'
import type { TopLevelSpec } from 'vega-lite'
import type {
  CategorySelection,
  PointerPosition,
  ProportionDatum,
} from '../features/workspace/types'

interface VegaDonutChartProps {
  data: ProportionDatum[]
  selectionEnabled?: boolean
  onSelectionChange?: (selection: CategorySelection | null) => void
  onSelectionStart?: () => void
  onSelectionComplete?: (
    selection: CategorySelection | null,
    anchor: PointerPosition,
  ) => void
}

function selectionFromSignal(value: unknown): CategorySelection | null {
  if (!value || typeof value !== 'object') return null
  const candidate = (value as { key?: unknown }).key
  if (!Array.isArray(candidate)) return null
  const categoryKeys = candidate.filter(
    (key): key is string => typeof key === 'string' && key.length > 0,
  )
  return categoryKeys.length ? { categoryKeys } : null
}

export function VegaDonutChart({
  data,
  selectionEnabled = false,
  onSelectionChange,
  onSelectionStart,
  onSelectionComplete,
}: VegaDonutChartProps) {
  const containerRef = useRef<HTMLDivElement>(null)
  const [error, setError] = useState(false)

  useEffect(() => {
    const container = containerRef.current
    if (!container) return
    let result: Result | undefined
    let disposed = false
    let latestSelection: CategorySelection | null = null
    const selectionListener = (_name: string, value: unknown) => {
      latestSelection = selectionFromSignal(value)
      onSelectionChange?.(latestSelection)
    }
    const handlePointerDown = () => onSelectionStart?.()
    const handleClick = (event: MouseEvent) => {
      const anchor = { x: event.clientX, y: event.clientY }
      window.setTimeout(() => {
        if (!disposed) onSelectionComplete?.(latestSelection, anchor)
      }, 0)
    }
    const accessLabels = new Set(['Open access', 'Closed access', 'Unknown'])
    const usesAccessPalette = data.every((datum) => accessLabels.has(datum.label))
    const spec: TopLevelSpec = {
      $schema: 'https://vega.github.io/schema/vega-lite/v6.json',
      width: 'container',
      height: 300,
      autosize: { type: 'fit', contains: 'padding' },
      data: {
        values: data.map((datum) => ({
          ...datum,
          percentageLabel: `${datum.percentage.toFixed(1)}%`,
        })),
      },
      layer: [
        {
          ...(selectionEnabled
            ? {
                params: [
                  {
                    name: 'slicePick',
                    select: { type: 'point', fields: ['key'], toggle: 'true' },
                  },
                ],
              }
            : {}),
          mark: {
            type: 'arc',
            innerRadius: 72,
            outerRadius: 126,
            stroke: '#ffffff',
            strokeWidth: 2,
            cursor: selectionEnabled ? 'pointer' : 'default',
          },
          encoding: {
            theta: { field: 'value', type: 'quantitative', stack: true },
            color: {
              field: 'label',
              type: 'nominal',
              title: null,
              ...(usesAccessPalette
                ? {
                    scale: {
                      domain: ['Open access', 'Closed access', 'Unknown'],
                      range: ['#3f765e', '#93aa9e', '#c9ceca'],
                    },
                  }
                : {}),
              legend: { orient: 'bottom' },
            },
            opacity: selectionEnabled
              ? {
                  condition: { param: 'slicePick', value: 1 },
                  value: 0.42,
                }
              : { value: 1 },
            tooltip: [
              {
                field: 'label',
                type: 'nominal',
                title: usesAccessPalette ? 'Access status' : 'Category',
              },
              {
                field: 'value',
                type: 'quantitative',
                title: usesAccessPalette ? 'Publications' : 'Value',
                format: ',d',
              },
              {
                field: 'percentage',
                type: 'quantitative',
                title: 'Share',
                format: '.2f',
              },
            ],
          },
        },
        {
          mark: { type: 'text', radius: 99, fontSize: 12, fontWeight: 600 },
          encoding: {
            theta: { field: 'value', type: 'quantitative', stack: true },
            text: {
              field: 'percentageLabel',
              type: 'nominal',
            },
            color: { value: '#ffffff' },
          },
        },
      ],
      config: {
        background: '#ffffff',
        view: { stroke: null },
      },
    }

    setError(false)
    container.addEventListener('pointerdown', handlePointerDown)
    container.addEventListener('click', handleClick)
    void embed(container, spec, { actions: false, renderer: 'svg' })
      .then((embedResult) => {
        if (disposed) embedResult.finalize()
        else {
          result = embedResult
          if (selectionEnabled) {
            result.view.addSignalListener('slicePick', selectionListener)
          }
        }
      })
      .catch((caughtError: unknown) => {
        console.error('Failed to render the donut chart.', caughtError)
        if (!disposed) setError(true)
      })

    return () => {
      disposed = true
      container.removeEventListener('pointerdown', handlePointerDown)
      container.removeEventListener('click', handleClick)
      if (result && selectionEnabled) {
        result.view.removeSignalListener('slicePick', selectionListener)
      }
      result?.finalize()
    }
  }, [data, onSelectionChange, onSelectionComplete, onSelectionStart, selectionEnabled])

  if (error) return <p className="chart-error">The chart could not be rendered.</p>
  return <div ref={containerRef} className="vega-chart" />
}
