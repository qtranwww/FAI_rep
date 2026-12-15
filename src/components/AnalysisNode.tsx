import { Handle, Position as FlowPosition, type Node, type NodeProps } from '@xyflow/react'
import {
  useCallback,
  type FormEvent,
  type KeyboardEvent,
} from 'react'
import { useAppDispatch, useAppSelector } from '../app/hooks'
import {
  beginFollowUp,
  setCurrentSelection,
  setPrompt,
  submitPrompt,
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
  const { followUpActive, pendingSelection, prompt } = useAppSelector(
    (state) => state.workspace,
  )
  const handleSelectionChange = useCallback(
    (selection: YearSelection | null) => {
      dispatch(setCurrentSelection(selection))
    },
    [dispatch],
  )
  const submitDisabled = !prompt.trim()

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()

    if (!submitDisabled) {
      dispatch(submitPrompt())
    }
  }

  function handleKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (event.key === 'Enter' && !event.shiftKey) {
      event.preventDefault()

      if (!submitDisabled) {
        dispatch(submitPrompt())
      }
    }
  }

  return (
    <article className="analysis-node">
      {artifact.kind === 'child' ? (
        <>
          <Handle id="target-top" type="target" position={FlowPosition.Top} />
          <Handle
            id="target-right"
            type="target"
            position={FlowPosition.Right}
          />
          <Handle
            id="target-bottom"
            type="target"
            position={FlowPosition.Bottom}
          />
          <Handle
            id="target-left"
            type="target"
            position={FlowPosition.Left}
          />
        </>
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
        {artifact.kind === 'root' && followUpActive && pendingSelection ? (
          <form
            className="inline-question nodrag nowheel nopan"
            onSubmit={handleSubmit}
          >
            <span>
              {pendingSelection.startYear}-{pendingSelection.endYear}
            </span>
            <textarea
              aria-label="Enter follow-up"
              value={prompt}
              onChange={(event) => dispatch(setPrompt(event.target.value))}
              onKeyDown={handleKeyDown}
              placeholder="Enter follow-up:"
              rows={2}
              autoFocus
            />
            <button type="submit" disabled={submitDisabled}>
              Send
            </button>
          </form>
        ) : null}
      </div>
      {artifact.kind === 'root' ? (
        <>
          <Handle id="source-top" type="source" position={FlowPosition.Top} />
          <Handle
            id="source-right"
            type="source"
            position={FlowPosition.Right}
          />
          <Handle
            id="source-bottom"
            type="source"
            position={FlowPosition.Bottom}
          />
          <Handle
            id="source-left"
            type="source"
            position={FlowPosition.Left}
          />
        </>
      ) : null}
    </article>
  )
}
