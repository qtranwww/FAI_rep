import { createSlice, type PayloadAction } from '@reduxjs/toolkit'
import {
  createDemoRoot,
  DEMO_PROMPT,
  isSupportedDemoPrompt,
} from './demoAnalysis'
import type { AnalysisArtifact, HistoryEntry, Position } from './types'

interface WorkspaceState {
  prompt: string
  root: AnalysisArtifact | null
  history: HistoryEntry[]
  nextHistoryId: number
}

const initialState: WorkspaceState = {
  prompt: '',
  root: null,
  history: [],
  nextHistoryId: 1,
}

function addHistory(
  state: WorkspaceState,
  type: HistoryEntry['type'],
  message: string,
) {
  state.history.push({
    id: state.nextHistoryId,
    type,
    message,
  })
  state.nextHistoryId += 1
}

const workspaceSlice = createSlice({
  name: 'workspace',
  initialState,
  reducers: {
    setPrompt(state, action: PayloadAction<string>) {
      state.prompt = action.payload
    },
    submitPrompt(state) {
      const submittedPrompt = state.prompt.trim()

      if (!submittedPrompt) {
        return
      }

      addHistory(state, 'question', submittedPrompt)

      if (state.root) {
        addHistory(state, 'error', 'This session already has a Root analysis.')
        state.prompt = ''
        return
      }

      if (!isSupportedDemoPrompt(submittedPrompt)) {
        addHistory(
          state,
          'error',
          `Unsupported demo question. Try: “${DEMO_PROMPT}”`,
        )
        return
      }

      state.root = createDemoRoot(submittedPrompt)
      state.prompt = ''
      addHistory(state, 'success', 'Created BM1 from demo fixture data.')
    },
    setRootPosition(state, action: PayloadAction<Position>) {
      if (state.root) {
        state.root.position = action.payload
      }
    },
  },
})

export const { setPrompt, setRootPosition, submitPrompt } =
  workspaceSlice.actions
export default workspaceSlice.reducer
