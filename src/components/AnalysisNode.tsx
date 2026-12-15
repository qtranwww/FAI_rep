import { Handle, Position as FlowPosition, type Node, type NodeProps } from '@xyflow/react'
import { useCallback } from 'react'
import { useAppDispatch, useAppSelector } from '../app/hooks'
import {
  beginFollowUp,
  setCurrentSelection,
} from '../features/workspace/workspaceSlice'
import type {
  AnalysisArtifact,
  YearSelection,
} from '../features/workspace/types'
import { VegaLineChart } from './VegaLineChart'

export type AnalysisNodeData = {
  artifact: AnalysisArtifact
}

export type AnalysisFlowNode = Node<AnalysisNodeData, 'analysis'>

export function AnalysisNode({ data }: NodeProps<AnalysisFlowNode>) {
  const { artifact } = data
  const dispatch = useAppDispatch()
  const currentSelection = useAppSelector(
    (state) => state.workspace.currentSelection,
  )
  const handleSelectionChange = useCallback(
    (selection: YearSelection | null) => {
      dispatch(setCurrentSelection(selection))
    },
    [dispatch],
  )

  return (
    <article className="analysis-node">
      {artifact.kind === 'child' ? (
        <Handle type="target" position={FlowPosition.Left} />
      ) : null}
      <header className="analysis-node__header">
        <span>{artifact.id}</span>
        <span className="fixture-label">{artifact.sourceLabel}</span>
      </header>
      <div className="analysis-node__body">
        <h2>{artifact.title}</h2>
        <p>{artifact.description}</p>
        <div className="nodrag nowheel nopan" aria-label={artifact.title}>
          <VegaLineChart
            data={artifact.data}
            selectionEnabled={artifact.kind === 'root'}
            onSelectionChange={
              artifact.kind === 'root' ? handleSelectionChange : undefined
            }
          />
        </div>
        {artifact.kind === 'root' && currentSelection ? (
          <div className="selection-actions nodrag nowheel nopan">
            <span>
              {currentSelection.startYear}-{currentSelection.endYear}
            </span>
            <div>
              <button type="button" onClick={() => dispatch(beginFollowUp())}>
                Ask Question
              </button>
              <button type="button" disabled>
                Filtering
              </button>
            </div>
          </div>
        ) : null}
      </div>
      {artifact.kind === 'root' ? (
        <Handle type="source" position={FlowPosition.Right} />
      ) : null}
    </article>
  )
}
