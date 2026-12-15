import type { AnalysisArtifact, Position, YearSelection } from './types'

export const DEMO_PROMPT = 'demo'

const ROOT_PLAN = {
  source: 'demo_publications',
  dimension: 'publication_year',
  metric: 'publication_count',
  chartType: 'line',
  fixedPredicates: [],
  linkedDimension: null,
} as const

const CHILD_PLAN = {
  source: 'demo_publications',
  dimension: 'publication_year',
  metric: 'publication_count',
  chartType: 'line',
  fixedPredicates: [],
  linkedDimension: 'publication_year',
} as const

const DEMO_PUBLICATIONS = [
  { year: 2020, publicationCount: 5120 },
  { year: 2021, publicationCount: 5348 },
  { year: 2022, publicationCount: 5612 },
  { year: 2023, publicationCount: 5870 },
  { year: 2024, publicationCount: 6035 },
  { year: 2025, publicationCount: 6198 },
]

function normalizePrompt(prompt: string) {
  return prompt.trim().toLowerCase().replace(/[?.!]+$/, '')
}

export function isSupportedDemoPrompt(prompt: string) {
  return normalizePrompt(prompt) === normalizePrompt(DEMO_PROMPT)
}

export function createDemoRoot(prompt: string): AnalysisArtifact {
  return {
    id: 'BM1',
    kind: 'root',
    parentId: null,
    title: 'Publications by year',
    description: '[Description]',
    sourceLabel: 'Demo fixture data',
    prompt,
    plan: { ...ROOT_PLAN, fixedPredicates: [] },
    position: { x: 120, y: 80 },
    linkedSelection: null,
    data: DEMO_PUBLICATIONS.map((datum) => ({ ...datum })),
  }
}

export function createDemoChild(
  root: AnalysisArtifact,
  prompt: string,
  selection: YearSelection,
  childIndex: number,
): AnalysisArtifact {
  const position = getChildPosition(root.position, childIndex)

  return {
    id: `BM${childIndex + 2}`,
    kind: 'child',
    parentId: root.id,
    title: `${selection.startYear}-${selection.endYear}`,
    description: '[Description]',
    sourceLabel: 'Demo fixture data',
    prompt,
    plan: { ...CHILD_PLAN, fixedPredicates: [] },
    position,
    linkedSelection: { ...selection },
    data: root.data
      .filter(
        (datum) =>
          datum.year >= selection.startYear && datum.year <= selection.endYear,
      )
      .map((datum) => ({ ...datum })),
  }
}

export function recomputeDemoChild(
  root: AnalysisArtifact,
  child: AnalysisArtifact,
  selection: YearSelection,
): AnalysisArtifact {
  return {
    ...child,
    title: `${selection.startYear}-${selection.endYear}`,
    description: '[Description]',
    linkedSelection: { ...selection },
    data: root.data
      .filter(
        (datum) =>
          datum.year >= selection.startYear && datum.year <= selection.endYear,
      )
      .map((datum) => ({ ...datum })),
  }
}

function getChildPosition(root: Position, childIndex: number): Position {
  const direction = childIndex % 4
  const ring = Math.floor(childIndex / 4) + 1
  const horizontalDistance = 570 * ring
  const verticalDistance = 440 * ring

  switch (direction) {
    case 0:
      return { x: root.x + horizontalDistance, y: root.y }
    case 1:
      return { x: root.x, y: root.y + verticalDistance }
    case 2:
      return { x: root.x - horizontalDistance, y: root.y }
    default:
      return { x: root.x, y: root.y - verticalDistance }
  }
}
