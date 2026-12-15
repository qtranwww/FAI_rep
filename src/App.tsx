import {
  Background,
  BackgroundVariant,
  Controls,
  ReactFlow,
} from '@xyflow/react'
import '@xyflow/react/dist/style.css'
import { useAppDispatch, useAppSelector } from './app/hooks'
import { setPrompt } from './features/workspace/workspaceSlice'
import './App.css'

function SendIcon() {
  return (
    <svg aria-hidden="true" viewBox="0 0 20 20">
      <path d="m5 10 5-5 5 5M10 5v10" />
    </svg>
  )
}

function Sidebar() {
  const dispatch = useAppDispatch()
  const prompt = useAppSelector((state) => state.workspace.prompt)

  return (
    <aside className="sidebar" aria-label="Chat sidebar">
      <div className="history" aria-label="Chat history" />

      <div className="prompt">
        <div className="prompt__field">
          <textarea
            id="analysis-prompt"
            aria-label="Enter prompt"
            value={prompt}
            onChange={(event) => dispatch(setPrompt(event.target.value))}
            placeholder="Enter prompt:"
            rows={3}
          />
          <button type="button" aria-label="Submit prompt" disabled>
            <SendIcon />
          </button>
        </div>
      </div>
    </aside>
  )
}

function AnalysisCanvas() {
  return (
    <main className="canvas" aria-label="Analysis canvas">
      <ReactFlow
        nodes={[]}
        edges={[]}
        minZoom={0.35}
        maxZoom={1.8}
        panOnDrag
        zoomOnDoubleClick={false}
        proOptions={{ hideAttribution: true }}
      >
        <Background
          variant={BackgroundVariant.Dots}
          gap={20}
          size={1.25}
          color="#a4a8a5"
        />
        <Controls position="bottom-right" showInteractive={false} />
      </ReactFlow>
    </main>
  )
}

function App() {
  return (
    <div className="app-shell">
      <Sidebar />
      <AnalysisCanvas />
    </div>
  )
}

export default App
