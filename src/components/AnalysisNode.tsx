import type { Node, NodeProps } from '@xyflow/react'
import type { AnalysisArtifact } from '../features/workspace/types'
import { VegaLineChart } from './VegaLineChart'

export type AnalysisNodeData = {
  artifact: AnalysisArtifact
}

export type AnalysisFlowNode = Node<AnalysisNodeData, 'analysis'>

export function AnalysisNode({ data }: NodeProps<AnalysisFlowNode>) {
  const { artifact } = data

  return (
    <article className="analysis-node">
      <header className="analysis-node__header">
        <span>{artifact.id}</span>
        <span className="fixture-label">{artifact.sourceLabel}</span>
      </header>
      <div className="analysis-node__body">
        <h2>{artifact.title}</h2>
        <p>{artifact.description}</p>
        <div className="nodrag nowheel" aria-label={artifact.title}>
          <VegaLineChart data={artifact.data} />
        </div>
      </div>
    </article>
  )
}
