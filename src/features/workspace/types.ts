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

export interface FixturePredicate {
  field: 'publication_year'
  operator: 'between'
  value: YearSelection
}

export interface FixtureAnalysisPlan {
  source: 'demo_publications'
  dimension: 'publication_year'
  metric: 'publication_count'
  chartType: 'line'
  fixedPredicates: FixturePredicate[]
  linkedDimension: 'publication_year' | null
}

export interface EffectiveParameters {
  linkedSelection: YearSelection | null
}

export interface AnalysisArtifact {
  id: string
  kind: 'root' | 'child'
  parentId: string | null
  title: string
  description: string
  sourceLabel: string
  prompt: string
  plan: FixtureAnalysisPlan
  position: Position
  linkedSelection: YearSelection | null
  data: PublicationDatum[]
}

export interface HistoryEntry {
  id: number
  type: 'question' | 'success' | 'error'
  message: string
}
