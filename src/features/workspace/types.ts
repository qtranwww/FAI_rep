export interface PublicationDatum {
  year: number
  publicationCount: number
}

export interface Position {
  x: number
  y: number
}

export interface YearSelection {
  startYear: number
  endYear: number
}

export interface PointerPosition {
  x: number
  y: number
}

export interface AnalysisArtifact {
  id: string
  kind: 'root' | 'child'
  parentId: string | null
  title: string
  description: string
  sourceLabel: string
  prompt: string
  position: Position
  linkedSelection: YearSelection | null
  data: PublicationDatum[]
}

export interface HistoryEntry {
  id: number
  type: 'question' | 'success' | 'error'
  message: string
}
