import { createSlice, type PayloadAction } from '@reduxjs/toolkit'
import {
  createDemoChild,
  createDemoRoot,
  DEMO_PROMPT,
  isSupportedDemoPrompt,
} from './demoAnalysis'
import type {
  AnalysisArtifact,
  HistoryEntry,
  Position,
  YearSelection,
} from './types'

interface WorkspaceState {
  prompt: string
  root: AnalysisArtifact | null
  children: AnalysisArtifact[]
  currentSelection: YearSelection | null
  pendingSelection: YearSelection | null
  followUpActive: boolean
  history: HistoryEntry[]
  nextHistoryId: number
}

const initialState: WorkspaceState = {
  prompt: '',
  root: null,
  children: [],
  currentSelection: null,
  pendingSelection: null,
  followUpActive: false,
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

      if (!isSupportedDemoPrompt(submittedPrompt)) {
        addHistory(
          state,
          'error',
          `Unsupported demo question. Try: "${DEMO_PROMPT}"`,
        )
        return
      }

      if (state.root) {
        if (!state.followUpActive || !state.pendingSelection) {
          addHistory(state, 'error', 'Select years and choose Ask Question.')
          state.prompt = ''
          return
        }

        const selection = { ...state.pendingSelection }
        const child = createDemoChild(
          state.root,
          submittedPrompt,
          selection,
          state.children.length,
          state.children,
        )

        state.children.push(child)
        state.prompt = ''
        state.followUpActive = false
        state.pendingSelection = null
        addHistory(
          state,
          'success',
          `Created ${child.id} for ${selection.startYear}-${selection.endYear}.`,
        )
        return
      }

      state.root = createDemoRoot(submittedPrompt)
      state.prompt = ''
      addHistory(state, 'success', 'Created BM1 from demo fixture data.')
    },
    setNodePosition(
      state,
      action: PayloadAction<{ nodeId: string; position: Position }>,
    ) {
      const { nodeId, position } = action.payload

      if (state.root?.id === nodeId) {
        state.root.position = position
        return
      }

      const child = state.children.find((artifact) => artifact.id === nodeId)

      if (child) {
        child.position = position
      }
    },
    setCurrentSelection(state, action: PayloadAction<YearSelection | null>) {
      state.currentSelection = action.payload
    },
    beginFollowUp(state) {
      if (!state.root || !state.currentSelection) {
        return
      }

      state.pendingSelection = { ...state.currentSelection }
      state.followUpActive = true
      state.prompt = ''
    },
  },
})

export const {
  beginFollowUp,
  setCurrentSelection,
  setNodePosition,
  setPrompt,
  submitPrompt,
} = workspaceSlice.actions
export default workspaceSlice.reducer
