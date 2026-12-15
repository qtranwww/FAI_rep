export interface PublicationDatum {
  year: number
  publicationCount: number
}

export interface Position {
  x: number
  y: number
}

export interface AnalysisArtifact {
  id: string
  kind: 'root'
  title: string
  description: string
  sourceLabel: string
  prompt: string
  position: Position
  data: PublicationDatum[]
}

export interface HistoryEntry {
  id: number
  type: 'question' | 'success' | 'error'
  message: string
}
