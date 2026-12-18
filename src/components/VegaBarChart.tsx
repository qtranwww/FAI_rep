import { useEffect, useRef, useState } from 'react'
import embed, { type Result } from 'vega-embed'
import type { TopLevelSpec } from 'vega-lite'
import type {
  CategoryDatum,
  CategorySelection,
  PointerPosition,
} from '../features/workspace/types'

interface VegaBarChartProps {
  data: CategoryDatum[]
  selectionEnabled?: boolean
  onSelectionChange?: (selection: CategorySelection | null) => void
  onSelectionStart?: () => void
  onSelectionComplete?: (
    selection: CategorySelection | null,
    anchor: PointerPosition,
  ) => void
  valueTitle?: string
  valueFormat?: string
  sortDirection?: 'asc' | 'desc'
}

function selectionFromSignal(value: unknown): CategorySelection | null {
  if (!value || typeof value !== 'object') return null
  const candidate = (value as { key?: unknown }).key
  if (!Array.isArray(candidate)) return null
  const categoryKeys = candidate.filter(
    (key): key is string => typeof key === 'string' && key.length > 0,
  )
  return categoryKeys.length > 0 ? { categoryKeys } : null
}

export function VegaBarChart({
  data,
  selectionEnabled = false,
  onSelectionChange,
  onSelectionStart,
  onSelectionComplete,
  valueTitle = 'Distinct publications',
  valueFormat = ',d',
  sortDirection = 'desc',
}: VegaBarChartProps) {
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
    const handlePointerDown = () => {
      onSelectionStart?.()
    }
    const handleClick = (event: MouseEvent) => {
      const anchor = { x: event.clientX, y: event.clientY }
      window.setTimeout(() => {
        if (!disposed) onSelectionComplete?.(latestSelection, anchor)
      }, 0)
    }
    const spec: TopLevelSpec = {
      $schema: 'https://vega.github.io/schema/vega-lite/v6.json',
      width: 'container',
      height: 280,
      autosize: { type: 'fit', contains: 'padding' },
      data: { values: data.map((datum) => ({ ...datum })) },
      ...(selectionEnabled
        ? {
            params: [
              {
                name: 'categoryPick',
                select: { type: 'point', fields: ['key'], toggle: 'true' },
              },
            ],
          }
        : {}),
      mark: { type: 'bar', cornerRadiusEnd: 3, cursor: selectionEnabled ? 'pointer' : 'default' },
      encoding: {
        color: selectionEnabled
          ? {
              condition: { param: 'categoryPick', value: '#315c48' },
              value: '#9eb3a8',
            }
          : { value: '#47745f' },
        y: {
          field: 'label',
          type: 'nominal',
          title: null,
          sort: sortDirection === 'asc' ? 'x' : '-x',
          axis: { labelLimit: 180 },
        },
        x: {
          field: 'value',
          type: 'quantitative',
          title: valueTitle,
        },
        tooltip: [
          { field: 'label', type: 'nominal', title: 'Name' },
          {
            field: 'value',
            type: 'quantitative',
            title: valueTitle,
            format: valueFormat,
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
    container.addEventListener('pointerdown', handlePointerDown)
    container.addEventListener('click', handleClick)
    void embed(container, spec, { actions: false, renderer: 'svg' })
      .then((embedResult) => {
        if (disposed) embedResult.finalize()
        else {
          result = embedResult
          if (selectionEnabled) {
            result.view.addSignalListener('categoryPick', selectionListener)
          }
        }
      })
      .catch((caughtError: unknown) => {
        console.error('Failed to render the bar chart.', caughtError)
        if (!disposed) setError(true)
      })

    return () => {
      disposed = true
      container.removeEventListener('pointerdown', handlePointerDown)
      container.removeEventListener('click', handleClick)
      if (result && selectionEnabled) {
        result.view.removeSignalListener('categoryPick', selectionListener)
      }
      result?.finalize()
    }
  }, [
    data,
    onSelectionChange,
    onSelectionComplete,
    onSelectionStart,
    selectionEnabled,
    sortDirection,
    valueFormat,
    valueTitle,
  ])

  if (error) return <p className="chart-error">The chart could not be rendered.</p>
  return <div ref={containerRef} className="vega-chart" />
}
