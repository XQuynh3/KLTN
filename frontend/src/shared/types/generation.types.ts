export type GenerationMode = 'B1' | 'B2' | 'B3' | 'M1'

export const generationModes: { id: GenerationMode; label: string; description: string }[] = [
  { id: 'B1', label: 'Direct Analytical Prompting', description: 'Generate a summary directly from the question and scoped analytical input.' },
  { id: 'B2', label: 'Query-Focused Fact Selection', description: 'Generate and rank candidate facts by relevance before summary generation.' },
  { id: 'B3', label: 'Iterative Tool-Augmented Reasoning', description: 'Iteratively use analytical tools and intermediate results before generating the summary.' },
]

export type SummaryRun = {
  id: string
  evidenceId: string
  reportId: string
  mode: GenerationMode
  generatedText: string
  evidenceReferences: string[]
  outputStatus: 'demo' | 'generated'
  metadata?: {
    model?: string
    promptVersion?: string
    config?: Record<string, string | number | boolean | null>
    source?: string
  }
}
