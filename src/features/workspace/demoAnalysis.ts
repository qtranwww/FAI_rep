import type { AnalysisArtifact, YearSelection } from './types'

export const DEMO_PROMPT = 'demo'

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
  return {
    id: `BM${childIndex + 2}`,
    kind: 'child',
    parentId: root.id,
    title: `${selection.startYear}-${selection.endYear}`,
    description: '[Description]',
    sourceLabel: 'Demo fixture data',
    prompt,
    position: {
      x: root.position.x + 650,
      y: root.position.y + childIndex * 390,
    },
    linkedSelection: { ...selection },
    data: root.data
      .filter(
        (datum) =>
          datum.year >= selection.startYear && datum.year <= selection.endYear,
      )
      .map((datum) => ({ ...datum })),
  }
}
