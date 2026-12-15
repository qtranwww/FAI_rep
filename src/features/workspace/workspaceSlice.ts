import { createSlice, type PayloadAction } from '@reduxjs/toolkit'

interface WorkspaceState {
  prompt: string
}

const initialState: WorkspaceState = {
  prompt: '',
}

const workspaceSlice = createSlice({
  name: 'workspace',
  initialState,
  reducers: {
    setPrompt(state, action: PayloadAction<string>) {
      state.prompt = action.payload
    },
  },
})

export const { setPrompt } = workspaceSlice.actions
export default workspaceSlice.reducer
